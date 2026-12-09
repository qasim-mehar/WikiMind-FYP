"""Services behind the pages: injected in tests, wired to Postgres in production."""

from __future__ import annotations

import importlib.util
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from psycopg.rows import dict_row

from ..chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    EmptyMessageError,
    PromotionRefusedError,
    ProposalNotFoundError,
    SummaryWatermarkError,
)
from ..chat.promote import (
    decide_proposal as decide_chat_proposal,
)
from ..chat.promote import (
    propose_summary,
    propose_synthesis,
)
from ..chat.store import (
    MAX_USER_TEXT_CHARS,
    ConversationStore,
    SqlConversationStore,
    StoredCitation,
)
from ..chat.store import ChatProposal as StoredProposal
from ..chat.store import Conversation as StoredConversation
from ..chat.store import Message as StoredMessage
from ..compile.graph import resolve_project
from ..config import redact
from ..db.connection import connect
from ..llm.cost import CostMeter, JsonlCostSink
from ..llm.embedder import FakeEmbedder, SentenceTransformerEmbedder
from ..llm.gemini import GeminiClient
from ..llm.protocols import LLMClient
from ..llm.secrets import load_dotenv
from ..qa.chat import ChatCitation, ChatTurnResult, answer_turn, tier_label_for
from ..qa.cli import QA_BASE_DELAY, QA_TIMEOUT_S
from ..qa.pipeline import answer_question
from ..qa.prompts import CALL_SITE_EMBED
from .config import WebConfig
from .ingest import compile_document
from .models import (
    AskView,
    ChatCitationView,
    ChatTurnView,
    CitationView,
    ClaimDetail,
    ConversationBriefView,
    ConversationListView,
    ConversationView,
    CorpusSnapshot,
    DocumentSummary,
    IngestOutcome,
    JobProgress,
    MessageView,
    ProposalView,
    SelectableFile,
)
from .progress import StageReporter
from .repository import Repository, SqlRepository

Asker = Callable[[str], AskView]
Ingestor = Callable[[Path, StageReporter], IngestOutcome]
ChatAsker = Callable[[UUID, str], ChatTurnResult]


class WebService(Protocol):
    """Everything the routes need, with no FastAPI or SQL in the pages."""

    def list_documents(self) -> list[DocumentSummary]: ...

    def claim_detail(self, claim_id: str) -> ClaimDetail | None: ...

    def selectable_files(self) -> list[SelectableFile]: ...

    def corpus(self) -> CorpusSnapshot: ...

    def ask(self, question: str) -> AskView: ...

    def start_ingest(self, path: Path) -> str: ...

    def progress(self, job_id: str) -> JobProgress | None: ...

    def create_conversation(self, title: str = "") -> ConversationView: ...

    def list_conversations(self, limit: int = 20, offset: int = 0) -> ConversationListView: ...

    def get_conversation(
        self, conversation_id: UUID, *, after_seq: int = 0, limit: int = 200
    ) -> tuple[ConversationView, tuple[MessageView, ...]] | None: ...

    def post_message(self, conversation_id: UUID, content: str) -> ChatTurnView: ...

    def create_proposal(self, conversation_id: UUID, kind: str) -> ProposalView: ...

    def list_proposals(self, conversation_id: UUID) -> tuple[ProposalView, ...]: ...

    def decide_proposal(self, proposal_id: UUID, decision: str) -> ProposalView: ...


def build_embedder(config: WebConfig, meter: CostMeter) -> tuple[object, str]:
    """Return the query embedder and a short, honest label for the page."""

    if config.embedder == "fake" or importlib.util.find_spec("sentence_transformers") is None:
        return (
            FakeEmbedder(meter=meter, call_site=CALL_SITE_EMBED),
            "deterministic local embedder (keyless fallback)",
        )
    return (
        SentenceTransformerEmbedder(meter=meter, call_site=CALL_SITE_EMBED),
        "BAAI/bge-small-en-v1.5 local embedder",
    )


class SqlWebService:
    """Real service: project-scoped SQL, metered clients, background ingest."""

    def __init__(
        self,
        config: WebConfig,
        *,
        repo: Repository | None = None,
        asker: Asker | None = None,
        ingestor: Ingestor | None = None,
        run_inline: bool = False,
        conversation_store: ConversationStore | None = None,
        chat_asker: ChatAsker | None = None,
        chat_project_id: UUID | None = None,
        promotion_drafter: LLMClient | None = None,
        promotion_meter: CostMeter | None = None,
    ) -> None:
        self.config = config
        self.repo: Repository = repo if repo is not None else SqlRepository(config)
        self._asker: Asker = asker if asker is not None else self._ask_live
        self._ingestor: Ingestor = (
            ingestor
            if ingestor is not None
            else lambda path, rep: compile_document(config, path, rep)
        )
        self.run_inline = run_inline
        self._jobs: dict[str, StageReporter] = {}
        self._jobs_lock = threading.Lock()
        # CRM-1 conversations (contract §d.1). Tests inject a fake store and
        # asker; production opens a dict_row/autocommit connection per call
        # and resolves the project from server config only. Partial injection
        # is refused: a fake store with the real asker would split reads and
        # writes across two different conversations backends.
        if conversation_store is not None and chat_asker is None:
            raise ValueError("chat_asker must be injected whenever conversation_store is injected")
        self._conversation_store = conversation_store
        self._chat_asker: ChatAsker = chat_asker if chat_asker is not None else self._chat_live
        self._chat_project_id = chat_project_id or uuid4()
        # Proposal generation calls the drafter lock-free (D9); tests inject
        # the keyless fake pair, production builds them lazily per request.
        if (promotion_drafter is None) != (promotion_meter is None):
            raise ValueError("promotion_drafter and promotion_meter must be injected together")
        self._promotion_drafter = promotion_drafter
        self._promotion_meter = promotion_meter

    def list_documents(self) -> list[DocumentSummary]:
        return self.repo.list_documents()

    def claim_detail(self, claim_id: str) -> ClaimDetail | None:
        return self.repo.claim_detail(claim_id)

    def selectable_files(self) -> list[SelectableFile]:
        return self.repo.selectable_files()

    def corpus(self) -> CorpusSnapshot:
        return self.repo.corpus()

    def ask(self, question: str) -> AskView:
        return self._asker(question)

    def start_ingest(self, path: Path) -> str:
        job_id = uuid4().hex[:12]
        reporter = StageReporter(job_id)
        with self._jobs_lock:
            self._jobs[job_id] = reporter
        if self.run_inline:
            self._run_job(path, reporter)
        else:
            threading.Thread(
                target=self._run_job, args=(path, reporter), daemon=True, name=f"webapp-{job_id}"
            ).start()
        return job_id

    def progress(self, job_id: str) -> JobProgress | None:
        with self._jobs_lock:
            reporter = self._jobs.get(job_id)
        return None if reporter is None else reporter.snapshot()

    # -- CRM-1 conversations (contract §d.1) --

    @contextmanager
    def _chat_store(self) -> Iterator[tuple[ConversationStore, UUID]]:
        """Yield (store, server-resolved project id) for one chat operation."""

        if self._conversation_store is not None:
            yield self._conversation_store, self._chat_project_id
            return
        conn = connect(self.config.db_dsn, row_factory=dict_row, autocommit=True)
        try:
            project = resolve_project(conn, self.config.project_ref)
            yield SqlConversationStore(conn), project.id
        finally:
            conn.close()

    @staticmethod
    def _drafter(meter: CostMeter) -> GeminiClient:
        """The pinned drafter, shared by chat, ask and proposal generation."""

        return GeminiClient(
            meter=meter,
            temperature=0.0,
            base_delay=QA_BASE_DELAY,
            timeout=QA_TIMEOUT_S,
        )

    def _promotion_clients(self) -> tuple[LLMClient, CostMeter]:
        """Injected fake pair in tests; the real metered clients otherwise."""

        if self._promotion_drafter is not None and self._promotion_meter is not None:
            return self._promotion_drafter, self._promotion_meter
        self.config.require_live()
        load_dotenv()
        meter = CostMeter(JsonlCostSink(self.config.costs_path))
        return self._drafter(meter), meter

    @staticmethod
    def _synthesis_title(
        store: ConversationStore, project_id: UUID, conversation: StoredConversation
    ) -> str:
        """The §d.2 display-title algorithm (the frozen request has no title)."""

        raw = conversation.title or ""
        if not raw.strip():
            for message in store.list_messages(project_id, conversation.id, limit=200):
                if message.role == "user" and message.content.strip():
                    raw = message.content
                    break
        collapsed = " ".join(raw.split())
        if not collapsed:
            return str(conversation.id)[:8]
        return collapsed[:80] + ("…" if len(collapsed) > 80 else "")

    def create_conversation(self, title: str = "") -> ConversationView:
        with self._chat_store() as (store, project_id):
            conversation = store.create_conversation(project_id, title=title)
        return self._conversation_view(conversation, include_summary=True)

    def list_conversations(self, limit: int = 20, offset: int = 0) -> ConversationListView:
        effective_limit = max(1, min(int(limit), 200))
        effective_offset = max(0, int(offset))
        with self._chat_store() as (store, project_id):
            conversations = store.list_conversations(
                project_id, limit=effective_limit, offset=effective_offset
            )
        return ConversationListView(
            conversations=tuple(
                self._conversation_view(item, include_summary=False) for item in conversations
            ),
            limit=effective_limit,
            offset=effective_offset,
        )

    def get_conversation(
        self, conversation_id: UUID, *, after_seq: int = 0, limit: int = 200
    ) -> tuple[ConversationView, tuple[MessageView, ...]] | None:
        with self._chat_store() as (store, project_id):
            conversation = store.get_conversation(project_id, conversation_id)
            if conversation is None:
                return None
            messages = store.list_messages(
                project_id,
                conversation_id,
                after_seq=max(0, int(after_seq)),
                limit=max(1, min(int(limit), 1000)),
            )
        return (
            self._conversation_view(conversation, include_summary=True),
            tuple(self._message_view(message) for message in messages),
        )

    def post_message(self, conversation_id: UUID, content: str) -> ChatTurnView:
        if not isinstance(content, str) or not content.strip():
            raise EmptyMessageError("message content must be non-blank text")
        if len(content) > MAX_USER_TEXT_CHARS:
            raise ChatStoreError(
                f"message content must be at most {MAX_USER_TEXT_CHARS} characters"
            )
        result = self._chat_asker(conversation_id, content)
        return ChatTurnView(
            conversation_id=str(result.conversation_id),
            user_message=self._message_view(result.user_message),
            assistant_message=self._message_view(result.assistant_message),
            answer=result.answer,
            standalone_question=result.standalone_question,
            tier=result.tier,
            tier_label=result.tier_label,
            sufficient=result.sufficient,
            citations=self._enrich_citations(result.citations),
            unverified_removed=result.unverified_removed,
            clarifying=result.clarifying,
            shadow_cost_usd=result.shadow_cost_usd,
        )

    def create_proposal(self, conversation_id: UUID, kind: str) -> ProposalView:
        """Generate a G1/G2 proposal through the shared library gates (§f.4).

        The frozen HTTP request carries only ``kind``, so a synthesis title is
        derived server-side from the conversation's display title (explicit
        title, else first user message, else short id).
        """

        if kind not in ("summary", "synthesis"):
            raise ChatStoreError("kind must be 'summary' or 'synthesis'")
        with self._chat_store() as (store, project_id):
            conversation = store.get_conversation(project_id, conversation_id)
            if conversation is None or conversation.status != "active":
                raise ConversationNotFoundError(f"conversation {conversation_id} not found")
            if kind == "summary":
                drafter, meter = self._promotion_clients()
                proposal = propose_summary(
                    store,
                    project_id,
                    conversation_id,
                    drafter=drafter,
                    meter=meter,
                    # An HTTP create is an explicit user request, so a prior
                    # rejection does not throttle it (the automatic turn hook
                    # still is; see chat.promote._guard_rejected_summary).
                    regenerate=True,
                )
            else:
                proposal = propose_synthesis(
                    store,
                    project_id,
                    conversation_id,
                    title=self._synthesis_title(store, project_id, conversation),
                )
        return self._proposal_view(proposal)

    def list_proposals(self, conversation_id: UUID) -> tuple[ProposalView, ...]:
        with self._chat_store() as (store, project_id):
            if store.get_conversation(project_id, conversation_id) is None:
                raise ConversationNotFoundError(f"conversation {conversation_id} not found")
            proposals = store.list_proposals(project_id, conversation_id)
        return tuple(self._proposal_view(proposal) for proposal in proposals)

    def decide_proposal(self, proposal_id: UUID, decision: str) -> ProposalView:
        """Reject through the store; apply through the revalidating library path."""

        if decision not in ("applied", "rejected"):
            raise ChatStoreError("decision must be 'applied' or 'rejected'")
        with self._chat_store() as (store, project_id):
            proposal = store.get_proposal(project_id, proposal_id)
            if proposal is None:
                raise ProposalNotFoundError(f"proposal {proposal_id} not found")
            parent = store.get_conversation(project_id, proposal.conversation_id)
            if parent is None or parent.status != "active":
                raise ConversationNotFoundError(
                    f"conversation {proposal.conversation_id} not found"
                )
            if proposal.status != "pending":
                raise PromotionRefusedError(
                    f"proposal {proposal_id} is not pending (status {proposal.status!r})"
                )
            try:
                decided = decide_chat_proposal(store, project_id, proposal_id, decision=decision)
            except (
                PromotionRefusedError,
                SummaryWatermarkError,
                ProposalNotFoundError,
                ConversationNotFoundError,
            ):
                raise
            except ChatStoreError as exc:
                # Existence/pending were just verified above, so a plain store
                # failure here is infrastructural, not a refusal (→ 502).
                raise RuntimeError(f"could not decide proposal: {exc}") from exc
        return self._proposal_view(decided)

    @staticmethod
    def _conversation_view(
        conversation: StoredConversation, *, include_summary: bool
    ) -> ConversationView:
        brief = conversation.brief
        return ConversationView(
            id=str(conversation.id),
            title=conversation.title,
            status=conversation.status,
            summary=conversation.summary if include_summary else None,
            summary_through_seq=conversation.summary_through_seq,
            brief=ConversationBriefView(
                question=brief.question,
                findings=tuple(brief.findings),
                contradictions=tuple(brief.contradictions),
                gaps=tuple(brief.gaps),
                sources=tuple(brief.sources),
            ),
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
        )

    def _message_view(self, message: StoredMessage) -> MessageView:
        tier_label: str | None = None
        if message.tier is not None:
            try:
                tier_label = tier_label_for(message.tier, bool(message.sufficient), message.content)
            except ValueError:
                tier_label = None
        return MessageView(
            id=str(message.id),
            conversation_id=str(message.conversation_id),
            seq=message.seq,
            role=message.role,
            content=message.content,
            turn_kind=message.turn_kind,
            standalone_question=message.standalone_question,
            tier=message.tier,
            tier_label=tier_label,
            sufficient=message.sufficient,
            citations=self._enrich_citations(message.citations),
            created_at=message.created_at,
        )

    def _enrich_citations(
        self, citations: Sequence[StoredCitation | ChatCitation]
    ) -> tuple[ChatCitationView, ...]:
        """Read-time enrichment; a claim gone at read time drops the citation."""

        views: list[ChatCitationView] = []
        for citation in citations:
            detail = self.repo.claim_detail(str(citation.claim_id))
            if detail is None:
                continue
            views.append(
                ChatCitationView(
                    claim_id=detail.claim_id,
                    ref=detail.ref,
                    document_slug=detail.document_slug or citation.document_slug,
                    node_status=detail.status,
                    text=detail.text,
                    document_title=detail.document_title,
                    source_uri=detail.source_uri,
                )
            )
        return tuple(views)

    @staticmethod
    def _proposal_view(proposal: StoredProposal) -> ProposalView:
        return ProposalView(
            id=str(proposal.id),
            conversation_id=str(proposal.conversation_id),
            kind=proposal.kind,
            status=proposal.status,
            payload=dict(proposal.payload) if isinstance(proposal.payload, dict) else {},
            applied_node_id=(
                str(proposal.applied_node_id) if proposal.applied_node_id is not None else None
            ),
            created_at=proposal.created_at,
            decided_at=proposal.decided_at,
        )

    def _chat_live(self, conversation_id: UUID, content: str) -> ChatTurnResult:
        """Real turn path: same connection object for store and answer_turn (§b.3)."""

        self.config.require_live()
        load_dotenv()
        meter = CostMeter(JsonlCostSink(self.config.costs_path))
        embedder, _retrieval_note = build_embedder(self.config, meter)
        drafter = self._drafter(meter)
        conn = connect(self.config.db_dsn, row_factory=dict_row, autocommit=True)
        try:
            project = resolve_project(conn, self.config.project_ref)
            store = SqlConversationStore(conn)
            # Cheap existence/active pre-check: answer_turn would only
            # discover an archived conversation at append_turn time, after
            # metered retrieval/compose calls have already been spent.
            existing = store.get_conversation(project.id, conversation_id)
            if existing is None or existing.status != "active":
                raise ConversationNotFoundError(f"conversation {conversation_id} not found")
            return answer_turn(
                store,
                conn,
                project.id,
                conversation_id,
                content,
                embedder=embedder,
                drafter=drafter,
                meter=meter,
            )
        finally:
            conn.close()

    def _run_job(self, path: Path, reporter: StageReporter) -> None:
        try:
            outcome = self._ingestor(path, reporter)
        except Exception as exc:  # noqa: BLE001 - the job page must show a redacted failure
            reporter.fail(redact(str(exc)))
            return
        reporter.finish(
            shadow_cost_usd=outcome.shadow_cost_usd,
            claims_committed=outcome.claims_committed,
            message=outcome.summary,
        )

    def _ask_live(self, question: str) -> AskView:
        self.config.require_live()
        load_dotenv()
        meter = CostMeter(JsonlCostSink(self.config.costs_path))
        embedder, retrieval_note = build_embedder(self.config, meter)
        drafter = self._drafter(meter)
        conn = connect(self.config.db_dsn, row_factory=dict_row, autocommit=True)
        try:
            project = resolve_project(conn, self.config.project_ref)
            result = answer_question(
                conn,
                project.id,
                question,
                embedder=embedder,
                drafter=drafter,
                meter=meter,
            )
        finally:
            conn.close()

        citations: list[CitationView] = []
        for citation in result.citations:
            detail = self.repo.claim_detail(citation.claim_id)
            claim = next(
                (
                    item
                    for item in result.claims
                    if str(item.claim_id) == citation.claim_id or item.ref == citation.claim_id
                ),
                None,
            )
            citations.append(
                CitationView(
                    claim_id=citation.claim_id,
                    ref=detail.ref if detail else (claim.ref if claim else citation.claim_id),
                    document_slug=citation.document_slug,
                    text=detail.text if detail else (claim.text if claim else ""),
                    status=detail.status if detail else (claim.node_status if claim else "unknown"),
                    source_uri=detail.source_uri if detail else citation.document_slug,
                )
            )
        return AskView(
            question=question,
            answer=result.answer,
            sufficient=result.sufficient,
            citations=tuple(citations),
            shadow_cost_usd=result.shadow_cost_usd,
            retrieved_claims=len(result.claims),
            unverified_removed=result.unverified_removed,
            truncated=result.truncated,
            retrieval_note=retrieval_note,
        )


def build_service() -> SqlWebService:
    """Production wiring. Called lazily on the first request, never at import."""

    load_dotenv()
    return SqlWebService(WebConfig.from_env())
