"""FastAPI TestClient tests for the CRM-1 conversation endpoints (contract §d.1).

No database, API key, or network is involved: the service is injected with a
fake in-memory conversation store, a fake chat asker, and a fake repository,
mirroring tests/test_webapp.py. The real asker path is exercised only far
enough to prove the WIKIMIND_LIVE guard refuses before any provider call.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from wikimind.chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    EmptyMessageError,
    ProposalNotFoundError,
)
from wikimind.chat.store import (
    ChatProposal,
    Conversation,
    ConversationBrief,
    Message,
    SqlConversationStore,
    StoredCitation,
)
from wikimind.llm import CostMeter, FakeLLM, InMemorySink
from wikimind.qa.chat import INSUFFICIENT_ANSWER, ChatCitation, ChatTurnResult, tier_label_for
from wikimind.qa.errors import AnswerGenerationError
from wikimind.webapp.app import create_app
from wikimind.webapp.config import WebConfig
from wikimind.webapp.models import (
    ClaimDetail,
    DocumentSummary,
    ProposalView,
    SelectableFile,
)
from wikimind.webapp.service import SqlWebService

PROJECT_ID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_PROJECT_ID = UUID("22222222-2222-4222-8222-222222222222")
CLAIM_ID = "11111111-2222-3333-4444-555555555555"
START = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)

CONVERSATION_KEYS = {
    "id",
    "title",
    "status",
    "summary",
    "summary_through_seq",
    "brief",
    "created_at",
    "updated_at",
}
BRIEF_KEYS = {"question", "findings", "contradictions", "gaps", "sources"}
MESSAGE_KEYS = {
    "id",
    "conversation_id",
    "seq",
    "role",
    "content",
    "turn_kind",
    "standalone_question",
    "tier",
    "tier_label",
    "sufficient",
    "citations",
    "created_at",
}
CITATION_KEYS = {
    "claim_id",
    "ref",
    "document_slug",
    "node_status",
    "text",
    "document_title",
    "source_uri",
}
TURN_KEYS = {
    "conversation_id",
    "user_message",
    "assistant_message",
    "answer",
    "standalone_question",
    "tier",
    "tier_label",
    "sufficient",
    "citations",
    "unverified_removed",
    "clarifying",
    "shadow_cost_usd",
}
PROPOSAL_KEYS = {
    "id",
    "conversation_id",
    "kind",
    "status",
    "payload",
    "applied_node_id",
    "created_at",
    "decided_at",
}


class FakeConversationStore:
    """In-memory ConversationStore honouring the §b.3 semantics the webapp uses."""

    def __init__(self) -> None:
        self.conversations: dict[UUID, Conversation] = {}
        self.messages: dict[UUID, list[Message]] = {}
        self.proposals: dict[UUID, ChatProposal] = {}
        self.calls: list[tuple[str, UUID]] = []
        self._tick = 0

    def _now(self) -> datetime:
        self._tick += 1
        return START + timedelta(seconds=self._tick)

    def _require(
        self, project_id: UUID, conversation_id: UUID, *, active_only: bool
    ) -> Conversation:
        conversation = self.get_conversation(project_id, conversation_id)
        if conversation is None or (active_only and conversation.status != "active"):
            raise ConversationNotFoundError(f"conversation {conversation_id} not found")
        return conversation

    def create_conversation(self, project_id: UUID, *, title: str = "") -> Conversation:
        self.calls.append(("create_conversation", project_id))
        now = self._now()
        conversation = Conversation(
            id=uuid4(),
            project_id=project_id,
            title=title,
            status="active",
            summary=None,
            summary_through_seq=0,
            brief=ConversationBrief(),
            created_at=now,
            updated_at=now,
        )
        self.conversations[conversation.id] = conversation
        self.messages[conversation.id] = []
        return conversation

    def get_conversation(self, project_id: UUID, conversation_id: UUID) -> Conversation | None:
        conversation = self.conversations.get(conversation_id)
        if conversation is None or conversation.project_id != project_id:
            return None
        return conversation

    def list_conversations(
        self, project_id: UUID, *, limit: int = 20, offset: int = 0, include_archived: bool = False
    ) -> list[Conversation]:
        self.calls.append(("list_conversations", project_id))
        clamped = max(1, min(int(limit), 200))
        rows = [
            item
            for item in self.conversations.values()
            if item.project_id == project_id and (include_archived or item.status == "active")
        ]
        rows.sort(key=lambda item: (-item.updated_at.timestamp(), str(item.id)))
        return rows[max(0, int(offset)) : max(0, int(offset)) + clamped]

    def list_messages(
        self, project_id: UUID, conversation_id: UUID, *, after_seq: int = 0, limit: int = 200
    ) -> list[Message]:
        self._require(project_id, conversation_id, active_only=False)
        clamped = max(1, min(int(limit), 1000))
        rows = [m for m in self.messages[conversation_id] if m.seq > after_seq]
        return sorted(rows, key=lambda m: m.seq)[:clamped]

    def append_turn(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        user_content: str,
        turn_kind: str,
        assistant_content: str,
        standalone_question: str,
        tier: str,
        sufficient: bool,
        citations=(),
    ) -> tuple[Message, Message]:
        if not user_content.strip() or not assistant_content.strip():
            raise EmptyMessageError("message content must be non-blank text")
        conversation = self._require(project_id, conversation_id, active_only=True)
        existing = self.messages[conversation_id]
        first_seq = (max((m.seq for m in existing), default=0)) + 1
        user = Message(
            id=uuid4(),
            project_id=project_id,
            conversation_id=conversation_id,
            seq=first_seq,
            role="user",
            content=user_content,
            turn_kind=turn_kind,
            standalone_question=None,
            tier=None,
            sufficient=None,
            citations=(),
            created_at=self._now(),
        )
        assistant = Message(
            id=uuid4(),
            project_id=project_id,
            conversation_id=conversation_id,
            seq=first_seq + 1,
            role="assistant",
            content=assistant_content,
            turn_kind=turn_kind,
            standalone_question=standalone_question,
            tier=tier,
            sufficient=sufficient,
            citations=tuple(citations),
            created_at=self._now(),
        )
        existing.extend([user, assistant])
        self.conversations[conversation_id] = replace(conversation, updated_at=self._now())
        return user, assistant

    def create_proposal(
        self, project_id: UUID, conversation_id: UUID, *, kind: str, payload: dict
    ) -> ChatProposal:
        self._require(project_id, conversation_id, active_only=True)
        for proposal_id, proposal in list(self.proposals.items()):
            if (
                proposal.project_id == project_id
                and proposal.conversation_id == conversation_id
                and proposal.kind == kind
                and proposal.status == "pending"
            ):
                self.proposals[proposal_id] = replace(proposal, status="superseded")
        proposal = ChatProposal(
            id=uuid4(),
            project_id=project_id,
            conversation_id=conversation_id,
            kind=kind,
            status="pending",
            payload=dict(payload),
            applied_node_id=None,
            created_at=self._now(),
            decided_at=None,
        )
        self.proposals[proposal.id] = proposal
        return proposal

    def get_proposal(self, project_id: UUID, proposal_id: UUID) -> ChatProposal | None:
        proposal = self.proposals.get(proposal_id)
        if proposal is None or proposal.project_id != project_id:
            return None
        return proposal

    def list_proposals(
        self, project_id: UUID, conversation_id: UUID, *, status: str | None = None
    ) -> list[ChatProposal]:
        rows = [
            item
            for item in self.proposals.values()
            if item.project_id == project_id
            and item.conversation_id == conversation_id
            and (status is None or item.status == status)
        ]
        return sorted(rows, key=lambda item: (item.created_at, str(item.id)))

    def archive_conversation(self, project_id: UUID, conversation_id: UUID) -> Conversation:
        conversation = self._require(project_id, conversation_id, active_only=False)
        archived = replace(conversation, status="archived", updated_at=self._now())
        self.conversations[conversation_id] = archived
        return archived

    def decide_proposal(
        self, project_id: UUID, proposal_id: UUID, *, decision: str, applied_node_id=None
    ) -> ChatProposal:
        proposal = self.get_proposal(project_id, proposal_id)
        if proposal is None:
            raise ProposalNotFoundError(f"proposal {proposal_id} not found")
        # Mirror the real store: deciding on an archived parent is not-found.
        self._require(project_id, proposal.conversation_id, active_only=True)
        if proposal.status != "pending":
            raise ChatStoreError(f"proposal {proposal_id} is not pending")
        decided = replace(
            proposal,
            status=decision,
            decided_at=self._now(),
            applied_node_id=applied_node_id if decision == "applied" else None,
        )
        self.proposals[proposal_id] = decided
        return decided


class FakeRepo:
    """Repository fake: one known claim (for enrichment), everything else empty."""

    def list_documents(self) -> list[DocumentSummary]:
        return []

    def claim_detail(self, claim_id: str) -> ClaimDetail | None:
        if claim_id != CLAIM_ID:
            return None
        return ClaimDetail(
            claim_id=CLAIM_ID,
            ref="c-111122223333",
            text="The model replaces recurrence with attention.",
            anchor_quote="attention instead of recurrence",
            document_slug="attention-is-all-you-need",
            document_title="Attention Is All You Need",
            source_uri="/sandbox/uploads/attention.txt",
            status="active",
        )

    def selectable_files(self) -> list[SelectableFile]:
        return []


class FakeChatAsker:
    """Mimics answer_turn over the fake store: persists both turns, or raises."""

    def __init__(
        self,
        store: FakeConversationStore,
        project_id: UUID,
        *,
        answer: str = "Attention replaces recurrence [c-111122223333].",
        citations: tuple[StoredCitation, ...] = (
            StoredCitation(claim_id=CLAIM_ID, document_slug="attention-is-all-you-need"),
        ),
        tier: str = "A",
        sufficient: bool = True,
        error: Exception | None = None,
    ) -> None:
        self.store = store
        self.project_id = project_id
        self.answer = answer
        self.citations = citations
        self.tier = tier
        self.sufficient = sufficient
        self.error = error
        self.calls: list[tuple[UUID, str]] = []

    def __call__(self, conversation_id: UUID, content: str) -> ChatTurnResult:
        self.calls.append((conversation_id, content))
        if self.error is not None:
            raise self.error
        user, assistant = self.store.append_turn(
            self.project_id,
            conversation_id,
            user_content=content,
            turn_kind="standalone",
            assistant_content=self.answer,
            standalone_question=content,
            tier=self.tier,
            sufficient=self.sufficient,
            citations=self.citations,
        )
        return ChatTurnResult(
            conversation_id=conversation_id,
            user_message=user,
            assistant_message=assistant,
            answer=self.answer,
            standalone_question=content,
            tier=self.tier,  # type: ignore[arg-type]
            tier_label=tier_label_for(self.tier, self.sufficient, self.answer),
            sufficient=self.sufficient,
            citations=tuple(
                ChatCitation(
                    claim_id=item.claim_id,
                    ref="c-111122223333",
                    document_slug=item.document_slug,
                    node_status="active",
                )
                for item in self.citations
            ),
            unverified_removed=0,
            clarifying=False,
            shadow_cost_usd=0.000123,
            ledger_events=2,
        )


def make_client(
    tmp_path: Path,
    *,
    live: bool = True,
    asker: FakeChatAsker | None = None,
    store: FakeConversationStore | None = None,
    repo: FakeRepo | None = None,
) -> tuple[TestClient, FakeConversationStore, SqlWebService]:
    fake_store = store if store is not None else FakeConversationStore()
    config = WebConfig(
        db_dsn="postgresql://wikimind@localhost:5432/wikimind_l17_sandbox",
        project_ref="webapp-sandbox",
        costs_path=tmp_path / "costs.jsonl",
        upload_dir=tmp_path / "uploads",
        live=live,
    )
    service = SqlWebService(
        config,
        repo=repo if repo is not None else FakeRepo(),
        conversation_store=fake_store,
        chat_asker=asker if asker is not None else FakeChatAsker(fake_store, PROJECT_ID),
        chat_project_id=PROJECT_ID,
    )
    return TestClient(create_app(service=service)), fake_store, service


def create_conversation(client: TestClient, title: str = "") -> dict:
    response = client.post("/conversations", json={"title": title} if title else {})
    assert response.status_code == 201
    return response.json()


def test_create_conversation_201_shape_and_server_project(tmp_path: Path) -> None:
    client, store, _service = make_client(tmp_path)

    response = client.post("/conversations", json={"title": "  My research  "})

    assert response.status_code == 201
    body = response.json()
    assert set(body) == CONVERSATION_KEYS
    assert body["title"] == "My research"
    assert body["status"] == "active"
    assert body["summary"] is None
    assert body["summary_through_seq"] == 0
    assert body["brief"] == {
        "question": "",
        "findings": [],
        "contradictions": [],
        "gaps": [],
        "sources": [],
    }
    assert body["created_at"].endswith("Z")
    assert body["updated_at"].endswith("Z")
    UUID(body["id"])  # parses as a UUID
    assert ("create_conversation", PROJECT_ID) in store.calls


def test_create_conversation_body_optional_and_project_id_smuggled_is_ignored(
    tmp_path: Path,
) -> None:
    client, store, _service = make_client(tmp_path)

    no_body = client.post("/conversations")
    assert no_body.status_code == 201
    assert no_body.json()["title"] == ""

    smuggled = client.post(
        "/conversations",
        json={"title": "x", "project_id": str(OTHER_PROJECT_ID)},
    )
    assert smuggled.status_code == 201
    assert "project_id" not in smuggled.json()
    assert all(project_id == PROJECT_ID for _method, project_id in store.calls)


def test_create_conversation_title_too_long_is_400(tmp_path: Path) -> None:
    client, _store, _service = make_client(tmp_path)

    too_long = client.post("/conversations", json={"title": "x" * 201})
    assert too_long.status_code == 400
    assert set(too_long.json()) == {"error"}

    at_limit = client.post("/conversations", json={"title": "x" * 200})
    assert at_limit.status_code == 201


def test_list_conversations_order_summary_null_and_paging_clamps(tmp_path: Path) -> None:
    client, _store, _service = make_client(tmp_path)
    first = create_conversation(client, "first")
    second = create_conversation(client, "second")
    third = create_conversation(client, "third")
    # Posting a turn bumps `first` to the newest updated_at.
    posted = client.post(f"/conversations/{first['id']}/messages", json={"content": "hello?"})
    assert posted.status_code == 201

    response = client.get("/conversations")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"conversations", "limit", "offset"}
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [item["id"] for item in body["conversations"]] == [
        first["id"],
        third["id"],
        second["id"],
    ]
    assert all(item["summary"] is None for item in body["conversations"])
    assert all(set(item) == CONVERSATION_KEYS for item in body["conversations"])

    clamped_low = client.get("/conversations?limit=0&offset=-5").json()
    assert clamped_low["limit"] == 1
    assert clamped_low["offset"] == 0
    assert len(clamped_low["conversations"]) == 1

    clamped_high = client.get("/conversations?limit=999&offset=2").json()
    assert clamped_high["limit"] == 200
    assert clamped_high["offset"] == 2
    assert len(clamped_high["conversations"]) == 1

    bad_paging = client.get("/conversations?limit=abc")
    assert bad_paging.status_code == 400
    assert set(bad_paging.json()) == {"error"}


def test_post_message_persists_both_turns_and_returns_verified_citations(
    tmp_path: Path,
) -> None:
    store = FakeConversationStore()
    asker = FakeChatAsker(store, PROJECT_ID)
    client, _fake_store, _service = make_client(tmp_path, store=store, asker=asker)
    conversation = create_conversation(client, "turns")

    response = client.post(
        f"/conversations/{conversation['id']}/messages",
        json={"content": "What replaces recurrence?", "project_id": str(OTHER_PROJECT_ID)},
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == TURN_KEYS
    assert body["conversation_id"] == conversation["id"]
    assert asker.calls == [(UUID(conversation["id"]), "What replaces recurrence?")]

    user_message = body["user_message"]
    assistant_message = body["assistant_message"]
    assert set(user_message) == MESSAGE_KEYS
    assert set(assistant_message) == MESSAGE_KEYS
    assert (user_message["seq"], user_message["role"]) == (1, "user")
    assert user_message["content"] == "What replaces recurrence?"
    assert user_message["tier"] is None
    assert user_message["tier_label"] is None
    assert user_message["citations"] == []
    assert (assistant_message["seq"], assistant_message["role"]) == (2, "assistant")
    assert assistant_message["tier"] == "A"
    assert assistant_message["tier_label"] == "Grounded"
    assert assistant_message["sufficient"] is True
    assert assistant_message["standalone_question"] == "What replaces recurrence?"

    assert body["tier"] == "A"
    assert body["tier_label"] == "Grounded"
    assert body["sufficient"] is True
    assert body["answer"] == "Attention replaces recurrence [c-111122223333]."
    assert body["standalone_question"] == "What replaces recurrence?"
    assert body["unverified_removed"] == 0
    assert body["clarifying"] is False
    assert body["shadow_cost_usd"] == pytest.approx(0.000123)

    assert len(body["citations"]) == 1
    citation = body["citations"][0]
    assert set(citation) == CITATION_KEYS
    assert citation == {
        "claim_id": CLAIM_ID,
        "ref": "c-111122223333",
        "document_slug": "attention-is-all-you-need",
        "node_status": "active",
        "text": "The model replaces recurrence with attention.",
        "document_title": "Attention Is All You Need",
        "source_uri": "/sandbox/uploads/attention.txt",
    }
    assert assistant_message["citations"] == body["citations"]

    # Both turns persisted, in the server project only.
    stored = store.messages[UUID(conversation["id"])]
    assert [message.seq for message in stored] == [1, 2]
    assert all(message.project_id == PROJECT_ID for message in stored)


def test_post_message_drops_citations_gone_at_read_time(tmp_path: Path) -> None:
    gone_claim = "99999999-8888-4777-8666-555555555555"
    store = FakeConversationStore()
    asker = FakeChatAsker(
        store,
        PROJECT_ID,
        citations=(StoredCitation(claim_id=gone_claim, document_slug="gone-doc"),),
    )
    client, _fake_store, _service = make_client(tmp_path, store=store, asker=asker)
    conversation = create_conversation(client)

    response = client.post(
        f"/conversations/{conversation['id']}/messages", json={"content": "anything?"}
    )

    assert response.status_code == 201
    assert response.json()["citations"] == []
    assert response.json()["assistant_message"]["citations"] == []


def test_get_conversation_returns_messages_and_paging(tmp_path: Path) -> None:
    client, _store, _service = make_client(tmp_path)
    conversation = create_conversation(client, "reading")
    for text in ("first question?", "second question?"):
        posted = client.post(
            f"/conversations/{conversation['id']}/messages", json={"content": text}
        )
        assert posted.status_code == 201

    response = client.get(f"/conversations/{conversation['id']}")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"conversation", "messages"}
    assert set(body["conversation"]) == CONVERSATION_KEYS
    assert body["conversation"]["id"] == conversation["id"]
    assert [m["seq"] for m in body["messages"]] == [1, 2, 3, 4]

    after = client.get(f"/conversations/{conversation['id']}?after_seq=3").json()
    assert [m["seq"] for m in after["messages"]] == [4]

    window = client.get(f"/conversations/{conversation['id']}?after_seq=1&limit=2").json()
    assert [m["seq"] for m in window["messages"]] == [2, 3]

    unknown = client.get(f"/conversations/{uuid4()}")
    assert unknown.status_code == 404
    assert set(unknown.json()) == {"error"}

    malformed = client.get("/conversations/not-a-uuid")
    assert malformed.status_code == 404
    assert set(malformed.json()) == {"error"}


def test_post_message_errors_404_and_400(tmp_path: Path) -> None:
    client, _store, _service = make_client(tmp_path)
    conversation = create_conversation(client)

    unknown = client.post(f"/conversations/{uuid4()}/messages", json={"content": "hi?"})
    assert unknown.status_code == 404
    assert set(unknown.json()) == {"error"}

    malformed = client.post("/conversations/nope/messages", json={"content": "hi?"})
    assert malformed.status_code == 404

    blank = client.post(f"/conversations/{conversation['id']}/messages", json={"content": "   "})
    assert blank.status_code == 400
    assert set(blank.json()) == {"error"}

    missing = client.post(f"/conversations/{conversation['id']}/messages", json={})
    assert missing.status_code == 400

    too_long = client.post(
        f"/conversations/{conversation['id']}/messages", json={"content": "x" * 4001}
    )
    assert too_long.status_code == 400


def test_post_message_live_guard_503_on_the_real_path(tmp_path: Path) -> None:
    # No fakes at all: the real asker must refuse before any DB/provider call.
    config = WebConfig(
        db_dsn="postgresql://wikimind@localhost:5432/wikimind_l17_sandbox",
        costs_path=tmp_path / "costs.jsonl",
        upload_dir=tmp_path / "uploads",
        live=False,
    )
    service = SqlWebService(config, repo=FakeRepo())
    client = TestClient(create_app(service=service))

    response = client.post(f"/conversations/{uuid4()}/messages", json={"content": "hello?"})

    assert response.status_code == 503
    assert "WIKIMIND_LIVE" in response.json()["error"]


def test_browsing_conversations_needs_no_live(tmp_path: Path) -> None:
    client, _store, _service = make_client(tmp_path, live=False)
    conversation = create_conversation(client, "offline")
    assert client.get("/conversations").status_code == 200
    assert client.get(f"/conversations/{conversation['id']}").status_code == 200


def test_partial_injection_is_refused(tmp_path: Path) -> None:
    config = WebConfig(
        db_dsn="postgresql://wikimind@localhost:5432/wikimind_l17_sandbox",
        costs_path=tmp_path / "costs.jsonl",
        upload_dir=tmp_path / "uploads",
        live=True,
    )
    with pytest.raises(ValueError, match="chat_asker must be injected"):
        SqlWebService(config, repo=FakeRepo(), conversation_store=FakeConversationStore())


def test_post_message_content_is_persisted_verbatim(tmp_path: Path) -> None:
    client, store, _service = make_client(tmp_path)
    conversation = create_conversation(client)

    response = client.post(
        f"/conversations/{conversation['id']}/messages",
        json={"content": "  padded question?  "},
    )

    assert response.status_code == 201
    assert response.json()["user_message"]["content"] == "  padded question?  "
    stored = store.messages[UUID(conversation["id"])]
    assert stored[0].content == "  padded question?  "


def test_post_message_upstream_failure_502_and_redacted(tmp_path: Path) -> None:
    store = FakeConversationStore()
    asker = FakeChatAsker(
        store,
        PROJECT_ID,
        error=AnswerGenerationError(
            "upstream failed postgresql://user:hunter2@db.example:5432/wikimind_sandbox"
        ),
    )
    client, _fake_store, _service = make_client(tmp_path, store=store, asker=asker)
    conversation = create_conversation(client)

    response = client.post(
        f"/conversations/{conversation['id']}/messages", json={"content": "hello?"}
    )

    assert response.status_code == 502
    assert set(response.json()) == {"error"}
    assert "hunter2" not in response.text
    # A failed turn persists nothing.
    assert store.messages[UUID(conversation["id"])] == []


def test_proposal_endpoints_create_list_and_decide_rejected(tmp_path: Path) -> None:
    client, store, _service = make_client(tmp_path)
    conversation = create_conversation(client, "proposals")
    cid = UUID(conversation["id"])

    # Generation now runs the real gates: this conversation has no verified
    # citations, so G2 refuses with the contract's 409 shape.
    refused = client.post(f"/conversations/{cid}/proposals", json={"kind": "synthesis"})
    assert refused.status_code == 409
    assert set(refused.json()) == {"error"}
    assert "P7" not in refused.json()["error"]
    assert store.list_proposals(PROJECT_ID, cid) == []

    bad_kind = client.post(f"/conversations/{cid}/proposals", json={"kind": "bogus"})
    assert bad_kind.status_code == 400

    unknown_conv = client.post(f"/conversations/{uuid4()}/proposals", json={"kind": "summary"})
    assert unknown_conv.status_code == 404

    # Seeded proposals list and decide (rejected) round-trip through the store.
    seeded = store.create_proposal(
        PROJECT_ID, cid, kind="summary", payload={"summary_through_seq": 2}
    )
    listed = client.get(f"/conversations/{cid}/proposals")
    assert listed.status_code == 200
    assert set(listed.json()) == {"proposals"}
    assert len(listed.json()["proposals"]) == 1
    view = listed.json()["proposals"][0]
    assert set(view) == PROPOSAL_KEYS
    assert view["id"] == str(seeded.id)
    assert view["conversation_id"] == str(cid)
    assert view["kind"] == "summary"
    assert view["status"] == "pending"
    assert view["payload"] == {"summary_through_seq": 2}
    assert view["applied_node_id"] is None
    assert view["decided_at"] is None

    rejected = client.post(f"/proposals/{seeded.id}/decide", json={"decision": "rejected"})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["decided_at"] is not None

    again = client.post(f"/proposals/{seeded.id}/decide", json={"decision": "rejected"})
    assert again.status_code == 409

    unknown = client.post(f"/proposals/{uuid4()}/decide", json={"decision": "rejected"})
    assert unknown.status_code == 404

    malformed = client.post("/proposals/not-a-uuid/decide", json={"decision": "rejected"})
    assert malformed.status_code == 404

    bad_decision = client.post(f"/proposals/{seeded.id}/decide", json={"decision": "maybe"})
    assert bad_decision.status_code == 400

    unknown_list = client.get(f"/conversations/{uuid4()}/proposals")
    assert unknown_list.status_code == 404

    applied_unknown = client.post(f"/proposals/{uuid4()}/decide", json={"decision": "applied"})
    assert applied_unknown.status_code == 404


class FakeProposalService:
    """Minimal injected service for the HTTP apply/reject route contract."""

    config = None

    def __init__(self) -> None:
        self.decisions: list[tuple[UUID, str]] = []

    def decide_proposal(self, proposal_id: UUID, decision: str) -> ProposalView:
        self.decisions.append((proposal_id, decision))
        return ProposalView(
            id=str(proposal_id),
            conversation_id=str(uuid4()),
            kind="summary",
            status=decision,
            payload={"summary_through_seq": 2},
            applied_node_id=str(uuid4()) if decision == "applied" else None,
            created_at=START,
            decided_at=START,
        )


def test_proposal_apply_and_reject_http_with_fake_service() -> None:
    service = FakeProposalService()
    client = TestClient(create_app(service=service))
    proposal_id = uuid4()

    applied = client.post(f"/proposals/{proposal_id}/decide", json={"decision": "applied"})
    assert applied.status_code == 200
    body = applied.json()
    assert body["status"] == "applied"
    assert body["applied_node_id"] is not None
    assert body["created_at"].endswith("Z")

    rejected = client.post(f"/proposals/{proposal_id}/decide", json={"decision": "rejected"})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["applied_node_id"] is None

    assert service.decisions == [(proposal_id, "applied"), (proposal_id, "rejected")]


def test_tier_labels_on_read_path(tmp_path: Path) -> None:
    cases = [
        ("C", False, "General background only.", "General knowledge"),
        ("C", False, INSUFFICIENT_ANSWER, "Insufficient evidence"),
        ("meta", True, "You asked about attention.", "From conversation"),
        ("clarify", False, "Which topic do you mean?", "Needs clarification"),
        ("B", False, "Grounded part.\n\nGeneral part.", "Mixed — insufficient evidence"),
    ]
    for tier, sufficient, answer, label in cases:
        store = FakeConversationStore()
        asker = FakeChatAsker(
            store,
            PROJECT_ID,
            answer=answer,
            citations=(),
            tier=tier,
            sufficient=sufficient,
        )
        client, _fake_store, _service = make_client(tmp_path, store=store, asker=asker)
        conversation = create_conversation(client)

        posted = client.post(
            f"/conversations/{conversation['id']}/messages", json={"content": "follow up?"}
        )
        assert posted.status_code == 201
        assert posted.json()["assistant_message"]["tier"] == tier
        assert posted.json()["assistant_message"]["tier_label"] == label

        fetched = client.get(f"/conversations/{conversation['id']}").json()
        assistant = fetched["messages"][1]
        assert assistant["tier_label"] == label


def test_cross_project_and_archived_conversations(tmp_path: Path) -> None:
    store = FakeConversationStore()
    client, _fake_store, _service = make_client(tmp_path, store=store)

    # A conversation (and proposal) belonging to another project is
    # indistinguishable from absent on every endpoint.
    foreign = store.create_conversation(OTHER_PROJECT_ID, title="foreign")
    foreign_proposal = store.create_proposal(
        OTHER_PROJECT_ID, foreign.id, kind="summary", payload={}
    )
    assert client.get(f"/conversations/{foreign.id}").status_code == 404
    assert (
        client.post(f"/conversations/{foreign.id}/messages", json={"content": "hi?"}).status_code
        == 404
    )
    assert client.get(f"/conversations/{foreign.id}/proposals").status_code == 404
    assert (
        client.post(f"/conversations/{foreign.id}/proposals", json={"kind": "summary"}).status_code
        == 404
    )
    assert (
        client.post(
            f"/proposals/{foreign_proposal.id}/decide", json={"decision": "rejected"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/proposals/{foreign_proposal.id}/decide", json={"decision": "applied"}
        ).status_code
        == 404
    )

    # Archived conversations stay readable but reject writes/decisions.
    conversation = create_conversation(client, "to archive")
    cid = UUID(conversation["id"])
    seeded = store.create_proposal(PROJECT_ID, cid, kind="summary", payload={})
    store.archive_conversation(PROJECT_ID, cid)

    assert client.get(f"/conversations/{cid}").status_code == 200
    assert client.post(f"/conversations/{cid}/messages", json={"content": "hi?"}).status_code == 404
    assert (
        client.post(f"/conversations/{cid}/proposals", json={"kind": "summary"}).status_code == 404
    )
    assert (
        client.post(f"/proposals/{seeded.id}/decide", json={"decision": "rejected"}).status_code
        == 404
    )
    assert (
        client.post(f"/proposals/{seeded.id}/decide", json={"decision": "applied"}).status_code
        == 404
    )


def test_summary_present_in_get_but_null_in_list(tmp_path: Path) -> None:
    client, store, _service = make_client(tmp_path)
    conversation = create_conversation(client, "summarised")
    cid = UUID(conversation["id"])
    current = store.get_conversation(PROJECT_ID, cid)
    assert current is not None
    store.conversations[cid] = replace(
        current, summary="rolling summary of the work so far", summary_through_seq=2
    )

    listed = client.get("/conversations").json()["conversations"]
    assert listed[0]["summary"] is None

    fetched = client.get(f"/conversations/{cid}").json()["conversation"]
    assert fetched["summary"] == "rolling summary of the work so far"
    assert fetched["summary_through_seq"] == 2


# --- DB-backed proposal path (template-spawned DB; skips without WIKIMIND_DB) --


def test_summary_proposal_create_and_apply_http_db_backed(test_dsn: str, tmp_path: Path) -> None:
    """One real create -> apply round trip through HTTP and the SQL service."""

    meter = CostMeter(InMemorySink())
    drafter = FakeLLM(
        [
            {"summary": "Compact summary of two turns."},
            {"summary": "Second summary."},
        ],
        meter=meter,
    )
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as conn:
        project_id = UUID(
            str(
                conn.execute(
                    "INSERT INTO projects (name) VALUES (%s) RETURNING id",
                    (f"webapp-p11-{uuid4().hex[:8]}",),
                ).fetchone()["id"]
            )
        )
        store = SqlConversationStore(conn)
        conversation = store.create_conversation(project_id, title="DB proposals")
        for n in (1, 2):
            store.append_turn(
                project_id,
                conversation.id,
                user_content=f"question {n}?",
                turn_kind="standalone",
                assistant_content=f"answer {n}",
                standalone_question=f"question {n}?",
                tier="A",
                sufficient=True,
            )

        config = WebConfig(
            db_dsn=test_dsn,
            project_ref="unused-for-chat",
            costs_path=tmp_path / "costs.jsonl",
            upload_dir=tmp_path / "uploads",
            live=False,
        )

        def _no_chat(_conversation_id: UUID, _content: str) -> ChatTurnResult:
            raise AssertionError("the proposal endpoints must not run a chat turn")

        service = SqlWebService(
            config,
            repo=FakeRepo(),
            conversation_store=store,
            chat_asker=_no_chat,
            chat_project_id=project_id,
            promotion_drafter=drafter,
            promotion_meter=meter,
        )
        client = TestClient(create_app(service=service))

        created = client.post(
            f"/conversations/{conversation.id}/proposals", json={"kind": "summary"}
        )
        assert created.status_code == 201, created.text
        proposal = created.json()
        assert proposal["status"] == "pending"
        assert proposal["kind"] == "summary"

        forged_node_id = uuid4()
        applied = client.post(
            f"/proposals/{proposal['id']}/decide",
            json={"decision": "applied", "applied_node_id": str(forged_node_id)},
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["status"] == "applied"
        # The client-supplied node id is ignored (extra="ignore"); the link is
        # always the node minted inside the apply transaction.
        assert UUID(body["applied_node_id"]) != forged_node_id
        node_id = UUID(body["applied_node_id"])
        node = conn.execute(
            "SELECT project_id, node_type FROM nodes WHERE id = %s", (node_id,)
        ).fetchone()
        assert node is not None
        assert UUID(str(node["project_id"])) == project_id
        assert node["node_type"] == "memory"

        refreshed = store.get_conversation(project_id, conversation.id)
        assert refreshed is not None
        assert refreshed.summary_through_seq == 4
        assert refreshed.summary == "Compact summary of two turns."

        # A proposal overtaken by a later watermark refuses at apply (409) and
        # stays pending with no second node.
        for n in (3, 4):
            store.append_turn(
                project_id,
                conversation.id,
                user_content=f"question {n}?",
                turn_kind="standalone",
                assistant_content=f"answer {n}",
                standalone_question=f"question {n}?",
                tier="A",
                sufficient=True,
            )
        second = client.post(
            f"/conversations/{conversation.id}/proposals", json={"kind": "summary"}
        )
        assert second.status_code == 201, second.text
        second_id = UUID(second.json()["id"])
        store.append_turn(
            project_id,
            conversation.id,
            user_content="question 5?",
            turn_kind="standalone",
            assistant_content="answer 5",
            standalone_question="question 5?",
            tier="A",
            sufficient=True,
        )
        store.update_summary(
            project_id,
            conversation.id,
            summary="manual newer summary",
            summary_through_seq=10,
        )
        stale = client.post(f"/proposals/{second_id}/decide", json={"decision": "applied"})
        assert stale.status_code == 409
        assert store.get_proposal(project_id, second_id).status == "pending"

        # The proposal (and its applied node) are invisible from another project.
        other = UUID(
            str(
                conn.execute(
                    "INSERT INTO projects (name) VALUES (%s) RETURNING id",
                    (f"webapp-p11-other-{uuid4().hex[:8]}",),
                ).fetchone()["id"]
            )
        )
        assert store.get_proposal(other, UUID(proposal["id"])) is None


def test_create_summary_proposal_live_guard_503(tmp_path: Path) -> None:
    client, _store, _service = make_client(tmp_path, live=False)
    conversation = create_conversation(client)

    refused = client.post(
        f"/conversations/{conversation['id']}/proposals", json={"kind": "summary"}
    )

    assert refused.status_code == 503
    assert set(refused.json()) == {"error"}


def test_create_synthesis_proposal_http_derives_title(tmp_path: Path) -> None:
    client, _store, _service = make_client(tmp_path)
    conversation = create_conversation(client, "  Findings on attention  ")
    posted = client.post(
        f"/conversations/{conversation['id']}/messages", json={"content": "what is known?"}
    )
    assert posted.status_code == 201

    created = client.post(
        f"/conversations/{conversation['id']}/proposals", json={"kind": "synthesis"}
    )

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "synthesis"
    assert body["status"] == "pending"
    assert body["payload"]["title"] == "Findings on attention"
    assert body["payload"]["claim_ids"] == [CLAIM_ID]
    assert body["payload"]["document_slugs"] == ["attention-is-all-you-need"]
