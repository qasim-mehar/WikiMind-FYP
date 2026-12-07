"""Append-only conversation store (CRM-1 contract §b.3).

Conversations/messages/proposals are memory-graph state: they answer "what
was asked", never "what is known". Messages are append-only — there is
deliberately no update/delete-message method. Every write runs inside the
canonical per-project writer lock on the caller's connection, emits its
audit event in the same transaction, and bumps ``updated_at``; reads are
lock-free and scoped by ``project_id`` (cross-project ids behave as
"not found").

Connection contract (frozen): the connection handed to
:class:`SqlConversationStore` must use ``row_factory=dict_row`` and
``autocommit=True`` (the production shape in ``qa/cli.py``); rows are
accessed by dict key only and the connection is never closed here.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from wikimind.chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    EmptyMessageError,
    ProposalNotFoundError,
    SummaryWatermarkError,
)
from wikimind.db.locks import with_writer_lock
from wikimind.integrity.events import emit_event

# --- §f numeric constants (canonical home: wikimind.chat.store) ---

DEFAULT_CONTEXT_TURNS = 12
MAX_CONTEXT_TURNS = 50
CONTEXT_CHAR_BUDGET = 12000
PER_TURN_CHAR_CAP = 2000
SUMMARY_CHAR_CAP = 4000
SUMMARY_TRIGGER_TURNS = 20
CARRY_OVER_MAX_CLAIMS = 20
MAX_USER_TEXT_CHARS = 4000

_ROLES = ("user", "assistant", "system")
_TURN_KINDS = ("meta", "followup", "standalone")
_TIERS = ("A", "B", "C", "meta", "clarify")
_PROPOSAL_KINDS = ("summary", "synthesis")
_PROPOSAL_STATUSES = ("pending", "applied", "rejected", "superseded")
_DECISIONS = ("applied", "rejected")

_CONVERSATION_COLUMNS = (
    "id, project_id, title, status, summary, summary_through_seq, brief, created_at, updated_at"
)
_MESSAGE_COLUMNS = (
    "id, project_id, conversation_id, seq, role, content, turn_kind, "
    "standalone_question, tier, sufficient, citations, created_at"
)
_PROPOSAL_COLUMNS = (
    "id, project_id, conversation_id, kind, status, payload, "
    "applied_node_id, created_at, decided_at"
)


# --- §b.2 dataclasses ---


@dataclass(frozen=True, slots=True)
class StoredCitation:
    """The §a JSONB element shape (verified-citation snapshot)."""

    claim_id: str  # full UUID, canonical lowercase str (Ruling 22)
    document_slug: str


@dataclass(frozen=True, slots=True)
class ConversationBrief:
    question: str = ""
    findings: tuple[str, ...] = ()
    contradictions: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()  # document slugs consulted (signals, §f.4)


@dataclass(frozen=True, slots=True)
class Conversation:
    id: UUID
    project_id: UUID
    title: str  # "" allowed; display title per §d.2 rule
    status: str  # "active" | "archived"
    summary: str | None
    summary_through_seq: int  # 0 = no summary yet
    brief: ConversationBrief  # {} in DB -> empty brief
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Message:
    id: UUID
    project_id: UUID
    conversation_id: UUID
    seq: int
    role: str  # "user" | "assistant" | "system"
    content: str
    turn_kind: str | None
    standalone_question: str | None
    tier: str | None  # "A"|"B"|"C"|"meta"|"clarify"|None
    sufficient: bool | None
    citations: tuple[StoredCitation, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ConversationContext:
    """``load_context`` return."""

    conversation: Conversation
    summary: str | None
    messages: tuple[Message, ...]  # seq > watermark; oldest→newest;
    # starts at a user message, no trailing unpaired user message (§b.3)


@dataclass(frozen=True, slots=True)
class ChatProposal:
    id: UUID
    project_id: UUID
    conversation_id: UUID
    kind: str  # "summary" | "synthesis"
    status: str  # "pending"|"applied"|"rejected"|"superseded"
    payload: dict  # §f.4 frozen shapes per kind
    applied_node_id: UUID | None
    created_at: datetime
    decided_at: datetime | None


# --- §b.3 protocol ---


class ConversationStore(Protocol):
    def create_conversation(self, project_id: UUID, *, title: str = "") -> Conversation: ...

    def append_message(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        role: str,
        content: str,
        turn_kind: str | None = None,
        standalone_question: str | None = None,
        tier: str | None = None,
        sufficient: bool | None = None,
        citations: Sequence[StoredCitation] = (),
    ) -> Message: ...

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
        citations: Sequence[StoredCitation] = (),
    ) -> tuple[Message, Message]: ...  # ONE writer-lock transaction, two seqs

    def get_conversation(self, project_id: UUID, conversation_id: UUID) -> Conversation | None: ...

    def list_conversations(
        self,
        project_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
        include_archived: bool = False,
    ) -> list[Conversation]: ...  # updated_at DESC, id tiebreak; clamped

    def load_context(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        max_turns: int = DEFAULT_CONTEXT_TURNS,
    ) -> ConversationContext: ...  # raises ConversationNotFoundError if missing/cross-project

    def list_messages(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[Message]: ...  # seq ASC; raises ConversationNotFoundError if missing

    def update_summary(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        summary: str,
        summary_through_seq: int,
    ) -> Conversation: ...

    def update_brief(
        self,
        project_id: UUID,
        conversation_id: UUID,
        brief: ConversationBrief,
    ) -> Conversation: ...

    def archive_conversation(self, project_id: UUID, conversation_id: UUID) -> Conversation: ...

    def create_proposal(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        kind: str,
        payload: dict,
    ) -> ChatProposal: ...

    def get_proposal(self, project_id: UUID, proposal_id: UUID) -> ChatProposal | None: ...

    def list_proposals(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        status: str | None = None,
    ) -> list[ChatProposal]: ...  # created_at ASC, id tiebreak

    def decide_proposal(
        self,
        project_id: UUID,
        proposal_id: UUID,
        *,
        decision: str,
        applied_node_id: UUID | None = None,
    ) -> ChatProposal: ...  # decision in ("applied","rejected"); pending only


# --- validation / mapping helpers ---


def _coerce_uuid(value: Any) -> UUID | None:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _clamp_int(value: Any, low: int, high: int, fallback: int) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    return max(low, min(number, high))


def _validate_content(content: Any) -> str:
    if not isinstance(content, str) or not content.strip():
        raise EmptyMessageError("message content must be non-blank text")
    return content


def _canonical_citations(citations: Any) -> tuple[StoredCitation, ...]:
    if citations is None:
        return ()
    canonical: list[StoredCitation] = []
    try:
        items = list(citations)
    except TypeError as exc:
        raise ChatStoreError("citations must be a sequence of StoredCitation") from exc
    for item in items:
        claim_id = getattr(item, "claim_id", None)
        slug = getattr(item, "document_slug", None)
        parsed = _coerce_uuid(claim_id) if claim_id is not None else None
        if parsed is None:
            raise ChatStoreError("citation claim_id must be a well-formed UUID")
        if not isinstance(slug, str) or not slug.strip():
            raise ChatStoreError("citation document_slug must be non-empty")
        canonical.append(StoredCitation(claim_id=str(parsed), document_slug=slug))
    return tuple(canonical)


def _validate_message_fields(
    *,
    role: Any,
    turn_kind: Any,
    tier: Any,
    sufficient: Any,
    standalone_question: Any,
    citations: tuple[StoredCitation, ...],
) -> None:
    if role not in _ROLES:
        raise ChatStoreError(f"role must be one of {_ROLES}, got {role!r}")
    if turn_kind is not None and turn_kind not in _TURN_KINDS:
        raise ChatStoreError(f"turn_kind must be one of {_TURN_KINDS}, got {turn_kind!r}")
    if tier is not None and tier not in _TIERS:
        raise ChatStoreError(f"tier must be one of {_TIERS}, got {tier!r}")
    if sufficient is not None and not isinstance(sufficient, bool):
        raise ChatStoreError("sufficient must be a bool or None")
    if standalone_question is not None and not isinstance(standalone_question, str):
        raise ChatStoreError("standalone_question must be a string or None")
    if role != "assistant":
        if tier is not None or sufficient is not None or standalone_question is not None:
            raise ChatStoreError(
                "tier/sufficient/standalone_question are settable only on assistant messages"
            )
        if citations:
            raise ChatStoreError("citations are settable only on assistant messages")


def _brief_from_json(value: Any) -> ConversationBrief:
    if value is None:
        return ConversationBrief()
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return ConversationBrief()
    if not isinstance(value, dict):
        return ConversationBrief()

    def _strings(key: str) -> tuple[str, ...]:
        raw = value.get(key)
        if isinstance(raw, (list, tuple)):
            return tuple(str(item) for item in raw)
        if raw is None:
            return ()
        return (str(raw),)

    return ConversationBrief(
        question=str(value.get("question") or ""),
        findings=_strings("findings"),
        contradictions=_strings("contradictions"),
        gaps=_strings("gaps"),
        sources=_strings("sources"),
    )


def _brief_to_json(brief: ConversationBrief) -> dict[str, Any]:
    return {
        "question": brief.question,
        "findings": list(brief.findings),
        "contradictions": list(brief.contradictions),
        "gaps": list(brief.gaps),
        "sources": list(brief.sources),
    }


def _citations_from_json(value: Any) -> tuple[StoredCitation, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    citations: list[StoredCitation] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        parsed = _coerce_uuid(item.get("claim_id"))
        slug = item.get("document_slug")
        if parsed is None or not isinstance(slug, str) or not slug:
            continue
        citations.append(StoredCitation(claim_id=str(parsed), document_slug=slug))
    return tuple(citations)


def _conversation_from_row(row: dict[str, Any]) -> Conversation:
    return Conversation(
        id=UUID(str(row["id"])),
        project_id=UUID(str(row["project_id"])),
        title=str(row["title"]),
        status=str(row["status"]),
        summary=row["summary"],
        summary_through_seq=int(row["summary_through_seq"]),
        brief=_brief_from_json(row["brief"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _message_from_row(row: dict[str, Any]) -> Message:
    return Message(
        id=UUID(str(row["id"])),
        project_id=UUID(str(row["project_id"])),
        conversation_id=UUID(str(row["conversation_id"])),
        seq=int(row["seq"]),
        role=str(row["role"]),
        content=str(row["content"]),
        turn_kind=row["turn_kind"],
        standalone_question=row["standalone_question"],
        tier=row["tier"],
        sufficient=row["sufficient"],
        citations=_citations_from_json(row["citations"]),
        created_at=row["created_at"],
    )


def _proposal_from_row(row: dict[str, Any]) -> ChatProposal:
    payload = row["payload"]
    return ChatProposal(
        id=UUID(str(row["id"])),
        project_id=UUID(str(row["project_id"])),
        conversation_id=UUID(str(row["conversation_id"])),
        kind=str(row["kind"]),
        status=str(row["status"]),
        payload=dict(payload) if isinstance(payload, dict) else payload,
        applied_node_id=(
            UUID(str(row["applied_node_id"])) if row["applied_node_id"] is not None else None
        ),
        created_at=row["created_at"],
        decided_at=row["decided_at"],
    )


# --- SQL store ---


class SqlConversationStore:
    """``ConversationStore`` over a dict_row/autocommit psycopg connection."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    # -- internal helpers (callers own lock/transaction scope) --

    def _fetch_conversation_row(
        self, project_id: UUID, conversation_id: UUID
    ) -> dict[str, Any] | None:
        row = self._conn.execute(
            f"SELECT {_CONVERSATION_COLUMNS} FROM conversations WHERE id = %s AND project_id = %s",
            (conversation_id, project_id),
        ).fetchone()
        return row

    def _require_conversation_row(
        self, project_id: UUID, conversation_id: UUID, *, active_only: bool
    ) -> dict[str, Any]:
        row = self._fetch_conversation_row(project_id, conversation_id)
        if row is None or (active_only and row["status"] != "active"):
            raise ConversationNotFoundError(
                f"conversation {conversation_id} not found in project {project_id}"
            )
        return row

    def _next_seq(self, project_id: UUID, conversation_id: UUID) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM messages "
            "WHERE conversation_id = %s AND project_id = %s",
            (conversation_id, project_id),
        ).fetchone()
        return int(row["next_seq"])

    def _insert_message(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        seq: int,
        role: str,
        content: str,
        turn_kind: str | None,
        standalone_question: str | None,
        tier: str | None,
        sufficient: bool | None,
        citations: tuple[StoredCitation, ...],
    ) -> dict[str, Any]:
        row = self._conn.execute(
            f"INSERT INTO messages (project_id, conversation_id, seq, role, content, "
            "turn_kind, standalone_question, tier, sufficient, citations) "
            f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_MESSAGE_COLUMNS}",
            (
                project_id,
                conversation_id,
                seq,
                role,
                content,
                turn_kind,
                standalone_question,
                tier,
                sufficient,
                Jsonb(
                    [{"claim_id": c.claim_id, "document_slug": c.document_slug} for c in citations]
                ),
            ),
        ).fetchone()
        return row

    def _touch(self, project_id: UUID, conversation_id: UUID) -> None:
        self._conn.execute(
            "UPDATE conversations SET updated_at = now() WHERE id = %s AND project_id = %s",
            (conversation_id, project_id),
        )

    def _append_locked(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        role: str,
        content: str,
        turn_kind: str | None,
        standalone_question: str | None,
        tier: str | None,
        sufficient: bool | None,
        citations: tuple[StoredCitation, ...],
        seq: int,
    ) -> dict[str, Any]:
        row = self._insert_message(
            project_id,
            conversation_id,
            seq=seq,
            role=role,
            content=content,
            turn_kind=turn_kind,
            standalone_question=standalone_question,
            tier=tier,
            sufficient=sufficient,
            citations=citations,
        )
        emit_event(
            self._conn,
            project_id,
            "conversation.message_appended",
            {
                "conversation_id": str(conversation_id),
                "message_id": str(row["id"]),
                "seq": int(row["seq"]),
                "role": role,
            },
        )
        return row

    @staticmethod
    def _ids(project_id: Any, conversation_id: Any) -> tuple[UUID, UUID]:
        pid = _coerce_uuid(project_id)
        if pid is None:
            raise ChatStoreError(f"invalid project_id {project_id!r}")
        cid = _coerce_uuid(conversation_id)
        if cid is None:
            raise ConversationNotFoundError(f"invalid conversation_id {conversation_id!r}")
        return pid, cid

    # -- writes --

    def create_conversation(self, project_id: UUID, *, title: str = "") -> Conversation:
        pid = _coerce_uuid(project_id)
        if pid is None:
            raise ChatStoreError(f"invalid project_id {project_id!r}")
        if not isinstance(title, str):
            raise ChatStoreError("title must be a string")
        try:
            with with_writer_lock(pid, conn=self._conn):
                row = self._conn.execute(
                    f"INSERT INTO conversations (project_id, title) VALUES (%s, %s) "
                    f"RETURNING {_CONVERSATION_COLUMNS}",
                    (pid, title),
                ).fetchone()
                emit_event(
                    self._conn,
                    pid,
                    "conversation.created",
                    {"conversation_id": str(row["id"]), "title": title},
                )
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not create conversation: {exc}") from exc
        return _conversation_from_row(row)

    def append_message(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        role: str,
        content: str,
        turn_kind: str | None = None,
        standalone_question: str | None = None,
        tier: str | None = None,
        sufficient: bool | None = None,
        citations: Sequence[StoredCitation] = (),
    ) -> Message:
        _validate_content(content)
        canonical = _canonical_citations(citations)
        _validate_message_fields(
            role=role,
            turn_kind=turn_kind,
            tier=tier,
            sufficient=sufficient,
            standalone_question=standalone_question,
            citations=canonical,
        )
        pid, cid = self._ids(project_id, conversation_id)
        try:
            with with_writer_lock(pid, conn=self._conn):
                self._require_conversation_row(pid, cid, active_only=True)
                seq = self._next_seq(pid, cid)
                row = self._append_locked(
                    pid,
                    cid,
                    role=role,
                    content=content,
                    turn_kind=turn_kind,
                    standalone_question=standalone_question,
                    tier=tier,
                    sufficient=sufficient,
                    citations=canonical,
                    seq=seq,
                )
                self._touch(pid, cid)
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not append message: {exc}") from exc
        return _message_from_row(row)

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
        citations: Sequence[StoredCitation] = (),
    ) -> tuple[Message, Message]:
        _validate_content(user_content)
        _validate_content(assistant_content)
        canonical = _canonical_citations(citations)
        if turn_kind not in _TURN_KINDS:
            raise ChatStoreError(f"turn_kind must be one of {_TURN_KINDS}, got {turn_kind!r}")
        if tier not in _TIERS:
            raise ChatStoreError(f"tier must be one of {_TIERS}, got {tier!r}")
        if not isinstance(sufficient, bool):
            raise ChatStoreError("sufficient must be a bool for append_turn")
        if not isinstance(standalone_question, str) or not standalone_question.strip():
            raise ChatStoreError("standalone_question must be non-blank text for append_turn")
        pid, cid = self._ids(project_id, conversation_id)
        try:
            with with_writer_lock(pid, conn=self._conn):
                self._require_conversation_row(pid, cid, active_only=True)
                first_seq = self._next_seq(pid, cid)
                user_row = self._append_locked(
                    pid,
                    cid,
                    role="user",
                    content=user_content,
                    turn_kind=turn_kind,
                    standalone_question=None,
                    tier=None,
                    sufficient=None,
                    citations=(),
                    seq=first_seq,
                )
                assistant_row = self._append_locked(
                    pid,
                    cid,
                    role="assistant",
                    content=assistant_content,
                    turn_kind=turn_kind,
                    standalone_question=standalone_question,
                    tier=tier,
                    sufficient=sufficient,
                    citations=canonical,
                    seq=first_seq + 1,
                )
                self._touch(pid, cid)
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not append turn: {exc}") from exc
        return _message_from_row(user_row), _message_from_row(assistant_row)

    def update_summary(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        summary: str,
        summary_through_seq: int,
    ) -> Conversation:
        pid, cid = self._ids(project_id, conversation_id)
        try:
            with with_writer_lock(pid, conn=self._conn):
                current = self._require_conversation_row(pid, cid, active_only=True)
                if not isinstance(summary, str) or not summary.strip():
                    raise SummaryWatermarkError("summary must be non-blank text")
                if isinstance(summary_through_seq, bool) or not isinstance(
                    summary_through_seq, int
                ):
                    raise SummaryWatermarkError("summary_through_seq must be an int")
                watermark = int(current["summary_through_seq"])
                if summary_through_seq < 1:
                    raise SummaryWatermarkError("summary_through_seq must be >= 1")
                if summary_through_seq < watermark:
                    raise SummaryWatermarkError("summary_through_seq must not move backwards")
                if summary_through_seq == watermark and summary == current["summary"]:
                    raise SummaryWatermarkError("summary already recorded at this watermark")
                max_row = self._conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM messages "
                    "WHERE conversation_id = %s AND project_id = %s",
                    (cid, pid),
                ).fetchone()
                if summary_through_seq > int(max_row["max_seq"]):
                    raise SummaryWatermarkError("summary_through_seq exceeds last message")
                target = self._conn.execute(
                    "SELECT role FROM messages WHERE conversation_id = %s "
                    "AND project_id = %s AND seq = %s",
                    (cid, pid, summary_through_seq),
                ).fetchone()
                if target is None or target["role"] != "assistant":
                    raise SummaryWatermarkError(
                        "summary_through_seq must name an assistant message"
                    )
                row = self._conn.execute(
                    "UPDATE conversations SET summary = %s, summary_through_seq = %s, "
                    f"updated_at = now() WHERE id = %s AND project_id = %s "
                    f"RETURNING {_CONVERSATION_COLUMNS}",
                    (summary, summary_through_seq, cid, pid),
                ).fetchone()
                emit_event(
                    self._conn,
                    pid,
                    "conversation.summary_updated",
                    {
                        "conversation_id": str(cid),
                        "summary_through_seq": int(summary_through_seq),
                    },
                )
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not update summary: {exc}") from exc
        return _conversation_from_row(row)

    def update_brief(
        self,
        project_id: UUID,
        conversation_id: UUID,
        brief: ConversationBrief,
    ) -> Conversation:
        if not isinstance(brief, ConversationBrief):
            raise ChatStoreError("brief must be a ConversationBrief")
        pid, cid = self._ids(project_id, conversation_id)
        try:
            with with_writer_lock(pid, conn=self._conn):
                self._require_conversation_row(pid, cid, active_only=True)
                row = self._conn.execute(
                    "UPDATE conversations SET brief = %s, updated_at = now() "
                    f"WHERE id = %s AND project_id = %s RETURNING {_CONVERSATION_COLUMNS}",
                    (Jsonb(_brief_to_json(brief)), cid, pid),
                ).fetchone()
                emit_event(
                    self._conn,
                    pid,
                    "conversation.brief_updated",
                    {"conversation_id": str(cid)},
                )
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not update brief: {exc}") from exc
        return _conversation_from_row(row)

    def archive_conversation(self, project_id: UUID, conversation_id: UUID) -> Conversation:
        pid, cid = self._ids(project_id, conversation_id)
        try:
            with with_writer_lock(pid, conn=self._conn):
                current = self._require_conversation_row(pid, cid, active_only=False)
                if current["status"] == "archived":
                    return _conversation_from_row(current)
                row = self._conn.execute(
                    "UPDATE conversations SET status = 'archived', updated_at = now() "
                    f"WHERE id = %s AND project_id = %s RETURNING {_CONVERSATION_COLUMNS}",
                    (cid, pid),
                ).fetchone()
                emit_event(
                    self._conn,
                    pid,
                    "conversation.archived",
                    {"conversation_id": str(cid)},
                )
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not archive conversation: {exc}") from exc
        return _conversation_from_row(row)

    def create_proposal(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        kind: str,
        payload: dict,
    ) -> ChatProposal:
        if kind not in _PROPOSAL_KINDS:
            raise ChatStoreError(f"kind must be one of {_PROPOSAL_KINDS}, got {kind!r}")
        if not isinstance(payload, dict):
            raise ChatStoreError("payload must be a dict")
        try:
            json.dumps(payload)
        except (TypeError, ValueError) as exc:
            raise ChatStoreError("payload must be JSON-serialisable") from exc
        pid, cid = self._ids(project_id, conversation_id)
        try:
            with with_writer_lock(pid, conn=self._conn):
                self._require_conversation_row(pid, cid, active_only=True)
                self._conn.execute(
                    "UPDATE chat_proposals SET status = 'superseded' "
                    "WHERE project_id = %s AND conversation_id = %s AND kind = %s "
                    "AND status = 'pending'",
                    (pid, cid, kind),
                )
                row = self._conn.execute(
                    f"INSERT INTO chat_proposals (project_id, conversation_id, kind, payload) "
                    f"VALUES (%s, %s, %s, %s) RETURNING {_PROPOSAL_COLUMNS}",
                    (pid, cid, kind, Jsonb(dict(payload))),
                ).fetchone()
                self._touch(pid, cid)
                emit_event(
                    self._conn,
                    pid,
                    "conversation.proposal_created",
                    {
                        "conversation_id": str(cid),
                        "proposal_id": str(row["id"]),
                        "kind": kind,
                    },
                )
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not create proposal: {exc}") from exc
        return _proposal_from_row(row)

    def decide_proposal(
        self,
        project_id: UUID,
        proposal_id: UUID,
        *,
        decision: str,
        applied_node_id: UUID | None = None,
    ) -> ChatProposal:
        if decision not in _DECISIONS:
            raise ChatStoreError(f"decision must be one of {_DECISIONS}, got {decision!r}")
        pid = _coerce_uuid(project_id)
        if pid is None:
            raise ChatStoreError(f"invalid project_id {project_id!r}")
        prop_id = _coerce_uuid(proposal_id)
        if prop_id is None:
            raise ProposalNotFoundError(f"invalid proposal_id {proposal_id!r}")
        applied_uuid: UUID | None = None
        if applied_node_id is not None:
            applied_uuid = _coerce_uuid(applied_node_id)
            if applied_uuid is None:
                raise ChatStoreError(f"invalid applied_node_id {applied_node_id!r}")
        try:
            with with_writer_lock(pid, conn=self._conn):
                current = self._conn.execute(
                    f"SELECT {_PROPOSAL_COLUMNS} FROM chat_proposals "
                    "WHERE id = %s AND project_id = %s",
                    (prop_id, pid),
                ).fetchone()
                if current is None:
                    raise ProposalNotFoundError(f"proposal {prop_id} not found in project {pid}")
                if current["status"] != "pending":
                    raise ChatStoreError(
                        f"proposal {prop_id} is not pending (status {current['status']!r})"
                    )
                # Archived-for-write: deciding touches the parent conversation,
                # so an archived conversation's proposals can no longer be decided.
                parent = self._fetch_conversation_row(pid, UUID(str(current["conversation_id"])))
                if parent is None or parent["status"] != "active":
                    raise ConversationNotFoundError(
                        f"conversation {current['conversation_id']} not found in project {pid}"
                    )
                row = self._conn.execute(
                    "UPDATE chat_proposals SET status = %s, decided_at = now(), "
                    "applied_node_id = %s WHERE id = %s AND project_id = %s "
                    f"RETURNING {_PROPOSAL_COLUMNS}",
                    (
                        decision,
                        applied_uuid if decision == "applied" else None,
                        prop_id,
                        pid,
                    ),
                ).fetchone()
                self._touch(pid, UUID(str(current["conversation_id"])))
                emit_event(
                    self._conn,
                    pid,
                    "conversation.proposal_decided",
                    {"proposal_id": str(prop_id), "status": decision},
                )
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not decide proposal: {exc}") from exc
        return _proposal_from_row(row)

    # -- reads (lock-free) --

    def get_conversation(self, project_id: UUID, conversation_id: UUID) -> Conversation | None:
        pid = _coerce_uuid(project_id)
        cid = _coerce_uuid(conversation_id)
        if pid is None or cid is None:
            return None
        try:
            row = self._fetch_conversation_row(pid, cid)
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not load conversation: {exc}") from exc
        return _conversation_from_row(row) if row is not None else None

    def list_conversations(
        self,
        project_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
        include_archived: bool = False,
    ) -> list[Conversation]:
        pid = _coerce_uuid(project_id)
        if pid is None:
            return []
        clamped_limit = _clamp_int(limit, 1, 200, 20)
        try:
            clamped_offset = max(0, int(offset))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            clamped_offset = 0
        try:
            rows = self._conn.execute(
                f"SELECT {_CONVERSATION_COLUMNS} FROM conversations "
                "WHERE project_id = %s AND (%s OR status = 'active') "
                "ORDER BY updated_at DESC, id ASC LIMIT %s OFFSET %s",
                (pid, bool(include_archived), clamped_limit, clamped_offset),
            ).fetchall()
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not list conversations: {exc}") from exc
        return [_conversation_from_row(row) for row in rows]

    def load_context(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        max_turns: int = DEFAULT_CONTEXT_TURNS,
    ) -> ConversationContext:
        pid, cid = self._ids(project_id, conversation_id)
        try:
            conv_row = self._require_conversation_row(pid, cid, active_only=False)
            rows = self._conn.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE project_id = %s AND conversation_id = %s AND seq > %s "
                "ORDER BY seq ASC",
                (pid, cid, int(conv_row["summary_through_seq"])),
            ).fetchall()
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not load context: {exc}") from exc

        conversation = _conversation_from_row(conv_row)
        messages = [_message_from_row(row) for row in rows]

        # Drop a trailing unpaired user message (manual append_message only).
        while messages and messages[-1].role == "user":
            messages.pop()

        turns_since_watermark = sum(1 for m in messages if m.role == "assistant")
        requested = _clamp_int(max_turns, 1, MAX_CONTEXT_TURNS, DEFAULT_CONTEXT_TURNS)
        effective = max(1, min(max(requested, turns_since_watermark), MAX_CONTEXT_TURNS))

        assistant_indices = [i for i, m in enumerate(messages) if m.role == "assistant"]
        if len(assistant_indices) > effective:
            first_included = assistant_indices[-effective]
            start = first_included
            if start > 0 and messages[start - 1].role == "user":
                start -= 1
            window = messages[start:]
        else:
            window = messages

        # Drop leading orphan messages so the window starts at a user message
        # (orphan assistants, and any leading system rows from manual appends).
        while window and window[0].role != "user":
            window = window[1:]

        return ConversationContext(
            conversation=conversation,
            summary=conversation.summary,
            messages=tuple(window),
        )

    def list_messages(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[Message]:
        pid, cid = self._ids(project_id, conversation_id)
        clamped_limit = _clamp_int(limit, 1, 1000, 200)
        try:
            after = int(after_seq)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            after = 0
        try:
            self._require_conversation_row(pid, cid, active_only=False)
            rows = self._conn.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE project_id = %s AND conversation_id = %s AND seq > %s "
                "ORDER BY seq ASC LIMIT %s",
                (pid, cid, after, clamped_limit),
            ).fetchall()
        except ChatStoreError:
            raise
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not list messages: {exc}") from exc
        return [_message_from_row(row) for row in rows]

    def get_proposal(self, project_id: UUID, proposal_id: UUID) -> ChatProposal | None:
        pid = _coerce_uuid(project_id)
        prop_id = _coerce_uuid(proposal_id)
        if pid is None or prop_id is None:
            return None
        try:
            row = self._conn.execute(
                f"SELECT {_PROPOSAL_COLUMNS} FROM chat_proposals WHERE id = %s AND project_id = %s",
                (prop_id, pid),
            ).fetchone()
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not load proposal: {exc}") from exc
        return _proposal_from_row(row) if row is not None else None

    def list_proposals(
        self,
        project_id: UUID,
        conversation_id: UUID,
        *,
        status: str | None = None,
    ) -> list[ChatProposal]:
        if status is not None and status not in _PROPOSAL_STATUSES:
            raise ChatStoreError(f"status must be one of {_PROPOSAL_STATUSES}, got {status!r}")
        pid = _coerce_uuid(project_id)
        cid = _coerce_uuid(conversation_id)
        if pid is None or cid is None:
            return []
        try:
            if status is None:
                rows = self._conn.execute(
                    f"SELECT {_PROPOSAL_COLUMNS} FROM chat_proposals "
                    "WHERE project_id = %s AND conversation_id = %s "
                    "ORDER BY created_at ASC, id ASC",
                    (pid, cid),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {_PROPOSAL_COLUMNS} FROM chat_proposals "
                    "WHERE project_id = %s AND conversation_id = %s AND status = %s "
                    "ORDER BY created_at ASC, id ASC",
                    (pid, cid, status),
                ).fetchall()
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not list proposals: {exc}") from exc
        return [_proposal_from_row(row) for row in rows]
