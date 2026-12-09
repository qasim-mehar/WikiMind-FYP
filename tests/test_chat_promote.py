"""CRM-1 P7: gated promotion G1/G2 (contract §f.4).

DB-backed against the production dict_row connection shape (skips cleanly
without ``WIKIMIND_DB``); the drafter is a scripted keyless fake.  Lock
discipline (D9) is asserted with ``writer_lock_held`` on the same backend.
"""

from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace
from uuid import UUID

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from wikimind.chat.brief import update_brief  # noqa: F401  (import-order smoke)
from wikimind.chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    PromotionRefusedError,
    ProposalNotFoundError,
    SummaryWatermarkError,
)
from wikimind.chat.promote import (
    apply_proposal,
    decide_proposal,
    propose_summary,
    propose_synthesis,
    render_synthesis_body,
)
from wikimind.chat.store import SqlConversationStore, StoredCitation
from wikimind.db.locks import writer_lock_held
from wikimind.llm import CostMeter, FakeLLM, InMemorySink, Usage
from wikimind.qa.prompts import SUMMARISE_PROMPT, claim_ref

SUMMARY_TEXT = "Summary: the conversation asked about X and found X is a thing."


@pytest.fixture
def chat_conn(test_dsn: str):  # type: ignore[no-untyped-def]
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as conn:
        yield conn


@pytest.fixture
def store(chat_conn):  # type: ignore[no-untyped-def]
    return SqlConversationStore(chat_conn)


@pytest.fixture
def project_id(chat_conn) -> UUID:  # type: ignore[no-untyped-def]
    row = chat_conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id",
        (f"promote-{uuid.uuid4().hex[:8]}",),
    ).fetchone()
    return UUID(str(row["id"]))


def _make_project(conn) -> UUID:  # type: ignore[no-untyped-def]
    row = conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id",
        (f"promote-other-{uuid.uuid4().hex[:8]}",),
    ).fetchone()
    return UUID(str(row["id"]))


def _turn(store, project_id, conversation_id, n, *, citations=(), tier="A", sufficient=True):  # type: ignore[no-untyped-def]
    return store.append_turn(
        project_id,
        conversation_id,
        user_content=f"question {n}?",
        turn_kind="standalone",
        assistant_content=f"answer {n}",
        standalone_question=f"question {n}?",
        tier=tier,
        sufficient=sufficient,
        citations=citations,
    )


def _seed_claim(conn, project_id, *, slug, text):  # type: ignore[no-untyped-def]
    """Insert one document/citation-node/claim; return (claim, citation_node, document)."""

    marker = uuid.uuid4().hex
    document_id = conn.execute(
        "INSERT INTO documents (project_id, sha256, source_uri, parser, "
        "prompt_version, model, schema_version) VALUES (%s, %s, %s, 'test', 'p', 'm', 'v1') "
        "RETURNING id",
        (project_id, hashlib.sha256(marker.encode()).hexdigest(), f"papers/{slug}.pdf"),
    ).fetchone()["id"]
    channel_id = f"ch-{marker}"
    conn.execute(
        "INSERT INTO channels (id, project_id, document_id, kind, ordinal, raw_text) "
        "VALUES (%s, %s, %s, 'section', 0, %s)",
        (channel_id, project_id, document_id, text),
    )
    node_id = conn.execute(
        "INSERT INTO nodes (project_id, slug, node_type) VALUES (%s, %s, 'citation') RETURNING id",
        (project_id, f"citation-{slug}-{marker[:8]}"),
    ).fetchone()["id"]
    claim_id = conn.execute(
        "INSERT INTO claims (project_id, citation_node_id, channel_id, document_id, "
        "anchor_quote, anchor_span, text) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (project_id, node_id, channel_id, document_id, text, Jsonb({}), text),
    ).fetchone()["id"]
    # Mirror compile: the citation node is sourced from its document.
    conn.execute(
        "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
        (project_id, node_id, document_id),
    )
    return UUID(str(claim_id)), UUID(str(node_id)), UUID(str(document_id))


def _fake_drafter(responses, meter):  # type: ignore[no-untyped-def]
    return FakeLLM(responses, meter=meter, usage=Usage(in_tokens=10, out_tokens=5))


def _events(conn, project_id, kind):  # type: ignore[no-untyped-def]
    return conn.execute(
        "SELECT kind, data FROM events WHERE project_id = %s AND kind = %s ORDER BY id",
        (project_id, kind),
    ).fetchall()


def _node_row(conn, project_id, node_id):  # type: ignore[no-untyped-def]
    return conn.execute(
        "SELECT slug, node_type, current_version_id FROM nodes WHERE id = %s AND project_id = %s",
        (node_id, project_id),
    ).fetchone()


def _rendered_text(conn, node_id):  # type: ignore[no-untyped-def]
    row = conn.execute(
        "SELECT rendered_text, version FROM node_versions WHERE node_id = %s ORDER BY version",
        (node_id,),
    ).fetchall()
    return [(r["version"], r["rendered_text"]) for r in row]


# --- render_synthesis_body (pure) ----------------------------------------------


def test_render_synthesis_body_payload_order_and_shape() -> None:
    claims = [
        SimpleNamespace(
            claim_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", text="Beta.", document_slug="paper-b"
        ),
        SimpleNamespace(
            claim_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
            text="Alpha.",
            document_slug="paper-a",
            ref="c-customref",
        ),
    ]
    payload = {
        "title": "Findings on X",
        "claim_ids": [
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            "cccccccc-cccc-4ccc-8ccc-cccccccccccc",  # not supplied: pure renderer skips
        ],
    }

    body = render_synthesis_body(payload, claims)

    assert body == (
        "Findings on X\n"
        "\n"
        "- Alpha. [c-customref] (paper-a)\n"
        f"- Beta. [{claim_ref(UUID('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'))}] (paper-b)"
    )


def test_render_synthesis_body_title_only() -> None:
    assert render_synthesis_body({"title": "T", "claim_ids": []}, []) == "T"


# --- G1 propose ------------------------------------------------------------------


def test_propose_summary_payload_metering_and_lock_free(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    _turn(store, project_id, conv.id, 2)

    held_during_call: list[bool] = []

    def responder(*, system, user, response_schema, call_site, max_retries, meta):  # type: ignore[no-untyped-def]
        held_during_call.append(writer_lock_held(chat_conn, project_id))
        assert system == SUMMARISE_PROMPT
        assert "Summarise the conversation above. Return JSON only." in user
        return {"summary": SUMMARY_TEXT}

    meter = CostMeter(InMemorySink())
    drafter = _fake_drafter([responder], meter)
    proposal = propose_summary(store, project_id, conv.id, drafter=drafter, meter=meter)

    assert proposal.kind == "summary"
    assert proposal.status == "pending"
    assert proposal.payload == {
        "summary": SUMMARY_TEXT,
        "summary_through_seq": 4,
        "memory_node_id": None,
    }
    # D9: neither the LLM call nor the pending proposal holds the writer lock.
    assert held_during_call == [False]
    assert writer_lock_held(chat_conn, project_id) is False
    # Metered through qa.summarise exactly once.
    assert [e.call_site for e in meter.events] == ["qa.summarise"]
    assert drafter.calls[0].meta == {"arm": "chat", "prompt_version": "qa-summarise-v1"}


def test_propose_summary_refused_without_turns_past_watermark(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    meter = CostMeter(InMemorySink())
    drafter = _fake_drafter([], meter)  # any call would raise AssertionError

    with pytest.raises(PromotionRefusedError):
        propose_summary(store, project_id, conv.id, drafter=drafter, meter=meter)
    assert store.list_proposals(project_id, conv.id) == []


def test_propose_summary_supersedes_pending_summary(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    meter = CostMeter(InMemorySink())

    first = propose_summary(
        store, project_id, conv.id, drafter=_fake_drafter([{"summary": "s1"}], meter), meter=meter
    )
    _turn(store, project_id, conv.id, 2)
    second = propose_summary(
        store, project_id, conv.id, drafter=_fake_drafter([{"summary": "s2"}], meter), meter=meter
    )

    assert store.get_proposal(project_id, first.id).status == "superseded"
    assert second.payload["summary_through_seq"] == 4


# --- G1 apply ----------------------------------------------------------------------


def test_apply_summary_mints_memory_node_advances_watermark_keeps_messages(
    store,
    project_id,
    chat_conn,  # type: ignore[no-untyped-def]
) -> None:
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    _turn(store, project_id, conv.id, 2)
    before = [(m.seq, m.role, m.content) for m in store.list_messages(project_id, conv.id)]

    meter = CostMeter(InMemorySink())
    proposal = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": SUMMARY_TEXT}], meter),
        meter=meter,
    )
    decided = apply_proposal(store, project_id, proposal.id)

    assert decided.status == "applied"
    node_id = decided.applied_node_id
    assert node_id is not None
    node = _node_row(chat_conn, project_id, node_id)
    assert node["slug"] == f"chat-memory-{proposal.id.hex[:12]}"
    assert node["node_type"] == "memory"
    assert node["current_version_id"] is not None
    # Version-1 render is exactly the summary text; memory nodes carry no sources.
    assert _rendered_text(chat_conn, node_id) == [(1, SUMMARY_TEXT)]
    assert (
        chat_conn.execute(
            "SELECT count(*) AS n FROM node_sources WHERE node_id = %s", (node_id,)
        ).fetchone()["n"]
        == 0
    )

    updated = store.get_conversation(project_id, conv.id)
    assert updated.summary == SUMMARY_TEXT
    assert updated.summary_through_seq == 4

    # Compaction never deletes messages.
    after = [(m.seq, m.role, m.content) for m in store.list_messages(project_id, conv.id)]
    assert after == before

    compacted = _events(chat_conn, project_id, "memory.compacted")
    assert [r["data"] for r in compacted] == [
        {
            "conversation_id": str(conv.id),
            "node_id": str(node_id),
            "summary_through_seq": 4,
        }
    ]
    assert [r["data"] for r in _events(chat_conn, project_id, "conversation.summary_updated")] == [
        {"conversation_id": str(conv.id), "summary_through_seq": 4}
    ]
    assert [r["data"] for r in _events(chat_conn, project_id, "conversation.proposal_decided")] == [
        {"proposal_id": str(proposal.id), "status": "applied"}
    ]
    assert writer_lock_held(chat_conn, project_id) is False

    # A second, non-pending apply is refused; a fresh G1 has nothing past the watermark.
    with pytest.raises(ChatStoreError):
        apply_proposal(store, project_id, proposal.id)
    with pytest.raises(PromotionRefusedError):
        propose_summary(
            store,
            project_id,
            conv.id,
            drafter=_fake_drafter([], CostMeter(InMemorySink())),
            meter=CostMeter(InMemorySink()),
        )


def test_apply_summary_stale_after_watermark_advanced(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    _turn(store, project_id, conv.id, 2)
    meter = CostMeter(InMemorySink())
    proposal = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": "stale summary"}], meter),
        meter=meter,
    )
    _turn(store, project_id, conv.id, 3)
    store.update_summary(project_id, conv.id, summary="manual summary", summary_through_seq=6)

    with pytest.raises(SummaryWatermarkError):
        apply_proposal(store, project_id, proposal.id)

    # Rollback is total: proposal still pending, no memory node minted.
    assert store.get_proposal(project_id, proposal.id).status == "pending"
    assert (
        chat_conn.execute(
            "SELECT count(*) AS n FROM nodes WHERE project_id = %s AND node_type = 'memory'",
            (project_id,),
        ).fetchone()["n"]
        == 0
    )


# --- G2 propose ----------------------------------------------------------------------


def test_propose_synthesis_first_seen_deduped_aligned(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    claim_a, _, _ = _seed_claim(chat_conn, project_id, slug="paper-a", text="Alpha does x.")
    claim_b, _, _ = _seed_claim(chat_conn, project_id, slug="paper-b", text="Beta does y.")
    cite_a = StoredCitation(claim_id=str(claim_a), document_slug="paper-a")
    cite_b = StoredCitation(claim_id=str(claim_b), document_slug="paper-b")

    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1, citations=(cite_a,))
    _turn(store, project_id, conv.id, 2, citations=(cite_b, cite_a))

    proposal = propose_synthesis(store, project_id, conv.id, title="  Findings on X  ")

    assert proposal.kind == "synthesis"
    assert proposal.payload == {
        "title": "Findings on X",
        "claim_ids": [str(claim_a), str(claim_b)],
        "document_slugs": ["paper-a", "paper-b"],
    }
    assert writer_lock_held(chat_conn, project_id) is False


def test_propose_synthesis_refused_for_general_only_conversation(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1, tier="C", sufficient=False)

    with pytest.raises(PromotionRefusedError):
        propose_synthesis(store, project_id, conv.id, title="Nope")

    assert store.list_proposals(project_id, conv.id) == []


def test_propose_synthesis_blank_title_refused(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    claim_a, _, _ = _seed_claim(chat_conn, project_id, slug="paper-a", text="Alpha does x.")
    conv = store.create_conversation(project_id)
    _turn(
        store,
        project_id,
        conv.id,
        1,
        citations=(StoredCitation(claim_id=str(claim_a), document_slug="paper-a"),),
    )

    with pytest.raises(PromotionRefusedError):
        propose_synthesis(store, project_id, conv.id, title="   ")


def test_propose_synthesis_caps_claim_ids_at_50(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    citations = tuple(
        StoredCitation(claim_id=str(uuid.uuid4()), document_slug="paper-x") for _ in range(55)
    )
    store.append_message(
        project_id,
        conv.id,
        role="assistant",
        content="many citations",
        tier="A",
        sufficient=True,
        citations=citations,
    )

    proposal = propose_synthesis(store, project_id, conv.id, title="Many")

    assert len(proposal.payload["claim_ids"]) == 50
    assert proposal.payload["claim_ids"] == [c.claim_id for c in citations[:50]]


# --- G2 apply --------------------------------------------------------------------------


def test_apply_synthesis_mints_node_ledger_sources_and_version(
    store,
    project_id,
    chat_conn,  # type: ignore[no-untyped-def]
) -> None:
    claim_a, _, doc_a = _seed_claim(chat_conn, project_id, slug="paper-a", text="Alpha does x.")
    claim_b, _, doc_b = _seed_claim(chat_conn, project_id, slug="paper-b", text="Beta does y.")
    conv = store.create_conversation(project_id)
    _turn(
        store,
        project_id,
        conv.id,
        1,
        citations=(StoredCitation(claim_id=str(claim_a), document_slug="paper-a"),),
    )
    _turn(
        store,
        project_id,
        conv.id,
        2,
        citations=(StoredCitation(claim_id=str(claim_b), document_slug="paper-b"),),
    )
    proposal = propose_synthesis(store, project_id, conv.id, title="Findings on X")

    decided = decide_proposal(store, project_id, proposal.id, decision="applied")

    node_id = decided.applied_node_id
    assert decided.status == "applied"
    assert node_id is not None
    node = _node_row(chat_conn, project_id, node_id)
    assert node["slug"] == f"chat-synthesis-{proposal.id.hex[:12]}"
    assert node["node_type"] == "synthetic"

    blocks = chat_conn.execute(
        "SELECT claim_id, position, block_type FROM ledger_blocks "
        "WHERE node_id = %s ORDER BY position",
        (node_id,),
    ).fetchall()
    assert [(str(r["claim_id"]), r["position"], r["block_type"]) for r in blocks] == [
        (str(claim_a), 0, "claim"),
        (str(claim_b), 1, "claim"),
    ]

    sources = {
        str(r["document_id"])
        for r in chat_conn.execute(
            "SELECT document_id FROM node_sources WHERE node_id = %s", (node_id,)
        ).fetchall()
    }
    assert sources == {str(doc_a), str(doc_b)}

    expected_body = (
        "Findings on X\n"
        "\n"
        f"- Alpha does x. [{claim_ref(claim_a)}] (paper-a)\n"
        f"- Beta does y. [{claim_ref(claim_b)}] (paper-b)"
    )
    assert _rendered_text(chat_conn, node_id) == [(1, expected_body)]
    assert [r["data"] for r in _events(chat_conn, project_id, "conversation.proposal_decided")] == [
        {"proposal_id": str(proposal.id), "status": "applied"}
    ]


def test_apply_synthesis_refused_when_claim_disappears(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    claim_a, _, _ = _seed_claim(chat_conn, project_id, slug="paper-a", text="Alpha does x.")
    conv = store.create_conversation(project_id)
    _turn(
        store,
        project_id,
        conv.id,
        1,
        citations=(StoredCitation(claim_id=str(claim_a), document_slug="paper-a"),),
    )
    proposal = propose_synthesis(store, project_id, conv.id, title="Findings")

    chat_conn.execute("DELETE FROM claims WHERE id = %s", (claim_a,))

    with pytest.raises(PromotionRefusedError):
        apply_proposal(store, project_id, proposal.id)
    assert store.get_proposal(project_id, proposal.id).status == "pending"
    assert (
        chat_conn.execute(
            "SELECT count(*) AS n FROM nodes WHERE project_id = %s AND node_type = 'synthetic'",
            (project_id,),
        ).fetchone()["n"]
        == 0
    )


# --- decide paths ------------------------------------------------------------------------


def test_decide_rejected_mints_nothing(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    claim_a, _, _ = _seed_claim(chat_conn, project_id, slug="paper-a", text="Alpha does x.")
    conv = store.create_conversation(project_id)
    _turn(
        store,
        project_id,
        conv.id,
        1,
        citations=(StoredCitation(claim_id=str(claim_a), document_slug="paper-a"),),
    )
    proposal = propose_synthesis(store, project_id, conv.id, title="Findings")

    decided = decide_proposal(store, project_id, proposal.id, decision="rejected")

    assert decided.status == "rejected"
    assert decided.applied_node_id is None
    assert (
        chat_conn.execute(
            "SELECT count(*) AS n FROM nodes WHERE project_id = %s AND node_type = 'synthetic'",
            (project_id,),
        ).fetchone()["n"]
        == 0
    )
    with pytest.raises(ChatStoreError):
        apply_proposal(store, project_id, proposal.id)


def test_decide_bad_decision_and_cross_project_apply(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    meter = CostMeter(InMemorySink())
    proposal = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": SUMMARY_TEXT}], meter),
        meter=meter,
    )

    with pytest.raises(ChatStoreError):
        decide_proposal(store, project_id, proposal.id, decision="maybe")

    other = _make_project(chat_conn)
    with pytest.raises(ProposalNotFoundError):
        apply_proposal(store, other, proposal.id)
    with pytest.raises(ProposalNotFoundError):
        apply_proposal(store, project_id, uuid.uuid4())

    # Cross-project attempts did not disturb the pending proposal.
    assert store.get_proposal(project_id, proposal.id).status == "pending"


# --- BLOCKER/MAJOR remediation regressions ---------------------------------------


def test_propose_summary_covers_oldest_prefix_when_budget_truncates(store, project_id) -> None:  # type: ignore[no-untyped-def]
    """Long histories: the watermark must never jump over unsummarised turns.

    The §c.2 builder keeps newest pairs within CONTEXT_CHAR_BUDGET, so a
    naive through_seq=last-assistant would silently drop the oldest turns.
    G1 must cover the oldest fitting prefix first, then the remainder.
    """

    conv = store.create_conversation(project_id)
    for n in range(1, 21):
        store.append_turn(
            project_id,
            conv.id,
            user_content=f"question {n} " + "u" * 700,
            turn_kind="standalone",
            assistant_content=f"answer {n} " + "a" * 700,
            standalone_question=f"question {n}?",
            tier="A",
            sufficient=True,
        )
    last_seq = 40
    meter = CostMeter(InMemorySink())
    drafter = _fake_drafter([{"summary": SUMMARY_TEXT}, {"summary": SUMMARY_TEXT}], meter)

    first = propose_summary(store, project_id, conv.id, drafter=drafter, meter=meter)
    through_first = first.payload["summary_through_seq"]
    assert 2 <= through_first < last_seq
    assert through_first % 2 == 0  # ends at an assistant message

    apply_proposal(store, project_id, first.id)
    assert store.get_conversation(project_id, conv.id).summary_through_seq == through_first
    # The not-yet-summarised remainder is still in context (no amnesia).
    ctx = store.load_context(project_id, conv.id)
    assert ctx.messages and ctx.messages[0].seq == through_first + 1

    # Further G1 rounds cover the next oldest chunks until the tail is reached.
    drafter = _fake_drafter([{"summary": SUMMARY_TEXT}] * 4, meter)
    through = through_first
    for _ in range(4):
        if through >= last_seq:
            break
        nxt = propose_summary(store, project_id, conv.id, drafter=drafter, meter=meter)
        through = nxt.payload["summary_through_seq"]
        assert through_first < through <= last_seq
        apply_proposal(store, project_id, nxt.id)
    assert through == last_seq
    assert store.get_conversation(project_id, conv.id).summary_through_seq == last_seq


def test_propose_on_archived_conversation_refused_before_llm(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    store.archive_conversation(project_id, conv.id)
    meter = CostMeter(InMemorySink())

    with pytest.raises(ConversationNotFoundError):
        propose_summary(store, project_id, conv.id, drafter=_fake_drafter([], meter), meter=meter)
    with pytest.raises(ConversationNotFoundError):
        propose_synthesis(store, project_id, conv.id, title="T")


def test_propose_summary_blank_refused_and_validation_retry(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    meter = CostMeter(InMemorySink())

    with pytest.raises(PromotionRefusedError):
        propose_summary(
            store,
            project_id,
            conv.id,
            drafter=_fake_drafter([{"summary": "   "}], meter),
            meter=meter,
        )
    assert store.list_proposals(project_id, conv.id) == []

    retry_drafter = _fake_drafter([{}, {"summary": SUMMARY_TEXT}], meter)
    proposal = propose_summary(store, project_id, conv.id, drafter=retry_drafter, meter=meter)
    assert proposal.payload["summary"] == SUMMARY_TEXT
    assert len(retry_drafter.calls) == 2
    assert "did not match the required JSON shape" in retry_drafter.calls[1].user


def test_apply_synthesis_refused_when_citation_node_retracted(
    store,
    project_id,
    chat_conn,  # type: ignore[no-untyped-def]
) -> None:
    claim_a, node_a, _ = _seed_claim(chat_conn, project_id, slug="paper-a", text="Alpha does x.")
    conv = store.create_conversation(project_id)
    _turn(
        store,
        project_id,
        conv.id,
        1,
        citations=(StoredCitation(claim_id=str(claim_a), document_slug="paper-a"),),
    )
    proposal = propose_synthesis(store, project_id, conv.id, title="Findings")
    chat_conn.execute("UPDATE nodes SET status = 'retracted' WHERE id = %s", (node_a,))

    with pytest.raises(PromotionRefusedError):
        apply_proposal(store, project_id, proposal.id)
    assert store.get_proposal(project_id, proposal.id).status == "pending"


def test_apply_synthesis_refused_for_uncited_claim_payload(
    store,
    project_id,
    chat_conn,  # type: ignore[no-untyped-def]
) -> None:
    claim_a, _, _ = _seed_claim(chat_conn, project_id, slug="paper-a", text="Alpha does x.")
    claim_b, _, _ = _seed_claim(chat_conn, project_id, slug="paper-b", text="Beta does y.")
    conv = store.create_conversation(project_id)
    _turn(
        store,
        project_id,
        conv.id,
        1,
        citations=(StoredCitation(claim_id=str(claim_a), document_slug="paper-a"),),
    )
    # A hand-minted payload naming a claim the conversation never cited must
    # not bypass the G2 verified-citation gate at apply time.
    manual = store.create_proposal(
        project_id,
        conv.id,
        kind="synthesis",
        payload={
            "title": "Smuggled",
            "claim_ids": [str(claim_b)],
            "document_slugs": ["paper-b"],
        },
    )

    with pytest.raises(PromotionRefusedError):
        apply_proposal(store, project_id, manual.id)
    assert store.get_proposal(project_id, manual.id).status == "pending"


def test_apply_rolls_back_on_post_mint_failure(
    store,
    project_id,
    chat_conn,
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    meter = CostMeter(InMemorySink())
    proposal = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": SUMMARY_TEXT}], meter),
        meter=meter,
    )

    def boom(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise psycopg.Error("simulated failure after minting")

    monkeypatch.setattr("wikimind.chat.promote.emit_event", boom)
    with pytest.raises(ChatStoreError):
        apply_proposal(store, project_id, proposal.id)
    monkeypatch.undo()

    # The whole apply transaction rolled back: no node, no watermark move.
    assert (
        chat_conn.execute(
            "SELECT count(*) AS n FROM nodes WHERE project_id = %s AND node_type = 'memory'",
            (project_id,),
        ).fetchone()["n"]
        == 0
    )
    updated = store.get_conversation(project_id, conv.id)
    assert updated.summary is None
    assert updated.summary_through_seq == 0
    assert store.get_proposal(project_id, proposal.id).status == "pending"


# --- P11: rejection cadence + applied_node_id integrity -------------------------


def test_propose_summary_after_rejection_waits_for_a_fresh_window(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    _turn(store, project_id, conv.id, 2)
    meter = CostMeter(InMemorySink())
    proposal = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": "first"}], meter),
        meter=meter,
    )
    decide_proposal(store, project_id, proposal.id, decision="rejected")

    # Nothing new: refused before any LLM call (an empty script would raise).
    with pytest.raises(PromotionRefusedError):
        propose_summary(store, project_id, conv.id, drafter=_fake_drafter([], meter), meter=meter)

    # One new turn is not a fresh trigger window.
    _turn(store, project_id, conv.id, 3)
    with pytest.raises(PromotionRefusedError):
        propose_summary(store, project_id, conv.id, drafter=_fake_drafter([], meter), meter=meter)

    # After SUMMARY_TRIGGER_TURNS new assistant turns, regeneration resumes.
    for n in range(4, 23):
        _turn(store, project_id, conv.id, n)
    again = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": "second"}], meter),
        meter=meter,
    )
    assert again.status == "pending"
    assert again.payload["summary"] == "second"
    assert again.payload["summary_through_seq"] > proposal.payload["summary_through_seq"]


def test_propose_summary_explicit_regenerate_bypasses_rejection_cooldown(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    meter = CostMeter(InMemorySink())
    proposal = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": "first"}], meter),
        meter=meter,
    )
    decide_proposal(store, project_id, proposal.id, decision="rejected")

    explicit = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": "retried"}], meter),
        meter=meter,
        regenerate=True,
    )
    assert explicit.payload["summary"] == "retried"


def test_applied_node_id_is_minted_in_the_proposal_project(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    meter = CostMeter(InMemorySink())
    proposal = propose_summary(
        store,
        project_id,
        conv.id,
        drafter=_fake_drafter([{"summary": SUMMARY_TEXT}], meter),
        meter=meter,
    )

    decided = apply_proposal(store, project_id, proposal.id)

    assert decided.applied_node_id is not None
    node = chat_conn.execute(
        "SELECT project_id FROM nodes WHERE id = %s", (decided.applied_node_id,)
    ).fetchone()
    assert node is not None
    assert UUID(str(node["project_id"])) == project_id

    # A proposal is invisible from any other project, so it cannot be applied
    # there (and applied_node_id can never be written cross-project).
    other = _make_project(chat_conn)
    with pytest.raises(ProposalNotFoundError):
        apply_proposal(store, other, proposal.id)


def test_apply_synthesis_refuses_payload_over_the_claim_cap(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    proposal = store.create_proposal(
        project_id,
        conv.id,
        kind="synthesis",
        payload={
            "title": "Too many",
            "claim_ids": [str(uuid.uuid4()) for _ in range(51)],
            "document_slugs": [],
        },
    )

    with pytest.raises(PromotionRefusedError):
        apply_proposal(store, project_id, proposal.id)

    assert store.get_proposal(project_id, proposal.id).status == "pending"


def test_apply_proposal_rejects_malformed_uuid_arguments(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    proposal = store.create_proposal(
        project_id,
        conv.id,
        kind="summary",
        payload={"summary": "s", "summary_through_seq": 2, "memory_node_id": None},
    )

    with pytest.raises(ChatStoreError):
        apply_proposal(store, "not-a-uuid", proposal.id)
    with pytest.raises(ProposalNotFoundError):
        apply_proposal(store, project_id, "not-a-uuid")


def test_require_project_node_rejects_cross_project(chat_conn, project_id) -> None:  # type: ignore[no-untyped-def]
    from wikimind.chat.promote import _require_project_node

    own = UUID(
        str(
            chat_conn.execute(
                "INSERT INTO nodes (project_id, slug, node_type) "
                "VALUES (%s, %s, 'memory') RETURNING id",
                (project_id, f"own-{uuid.uuid4().hex[:8]}"),
            ).fetchone()["id"]
        )
    )
    other = _make_project(chat_conn)
    foreign = UUID(
        str(
            chat_conn.execute(
                "INSERT INTO nodes (project_id, slug, node_type) "
                "VALUES (%s, %s, 'memory') RETURNING id",
                (other, f"foreign-{uuid.uuid4().hex[:8]}"),
            ).fetchone()["id"]
        )
    )

    _require_project_node(chat_conn, project_id, own)  # same project: fine
    with pytest.raises(ChatStoreError):
        _require_project_node(chat_conn, project_id, foreign)
