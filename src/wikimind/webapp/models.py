"""Small, database-free view models shared by the pages and the services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..chat.store import MAX_USER_TEXT_CHARS


@dataclass(frozen=True, slots=True)
class DocumentSummary:
    """One document row as shown on the Documents page."""

    id: str
    title: str
    slug: str
    claim_count: int
    sha256: str
    source_uri: str
    parser: str
    added_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CorpusClaim:
    """One stored claim with its anchor quote, document, and node status."""

    id: str
    ref: str
    text: str
    anchor_quote: str
    document_slug: str
    document_title: str
    source_uri: str
    node_status: str


@dataclass(frozen=True, slots=True)
class CorpusNode:
    """One non-memory node with its document links and outgoing edges."""

    id: str
    slug: str
    title: str
    node_type: str
    description: str
    document_slugs: tuple[str, ...]
    edges: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class CorpusSnapshot:
    """Read-only projection of one project for the web interface."""

    project: str
    documents: tuple[DocumentSummary, ...]
    claims: tuple[CorpusClaim, ...]
    nodes: tuple[CorpusNode, ...]


@dataclass(frozen=True, slots=True)
class ClaimDetail:
    """The claim behind a citation, plus its source document and trust status."""

    claim_id: str
    ref: str
    text: str
    anchor_quote: str
    document_slug: str
    document_title: str
    source_uri: str
    status: str


@dataclass(frozen=True, slots=True)
class CitationView:
    """A rendered citation: clickable short ref + the underlying claim/document."""

    claim_id: str
    ref: str
    document_slug: str
    text: str
    status: str
    source_uri: str


@dataclass(frozen=True, slots=True)
class AskView:
    """Everything the Ask page needs after one QA pipeline call."""

    question: str
    answer: str
    sufficient: bool
    citations: tuple[CitationView, ...]
    shadow_cost_usd: float
    retrieved_claims: int
    unverified_removed: int
    truncated: bool
    retrieval_note: str = ""


@dataclass(frozen=True, slots=True)
class IngestOutcome:
    """Result of one compile invocation started from the Add page."""

    shadow_cost_usd: float
    claims_committed: int
    documents_registered: int
    summary: str


@dataclass(frozen=True, slots=True)
class JobProgress:
    """Immutable snapshot of an ingest job's visible stage log."""

    id: str
    state: str  # running | done | failed
    stages: tuple[str, ...]
    shadow_cost_usd: float = 0.0
    claims_committed: int = 0
    message: str = ""


@dataclass(frozen=True, slots=True)
class SelectableFile:
    """A local file the Add page can select instead of uploading bytes."""

    path: Path
    name: str
    size: int


# --- CRM-1 conversation HTTP surface (contract §d.1) -------------------------
#
# Request models use ``extra="ignore"``: a client-supplied ``project_id``
# (or any other extra key) is never honoured and never echoed — the project
# always comes from server configuration. Response views mirror the frozen
# §d wire shapes; datetimes are rendered ISO8601-Z by the routes.


class CreateConversationRequest(BaseModel):
    """Optional body for ``POST /conversations``."""

    model_config = ConfigDict(extra="ignore")

    title: str | None = None


class PostMessageRequest(BaseModel):
    """Body for ``POST /conversations/{id}/messages`` (1..4000 chars, §d.1)."""

    model_config = ConfigDict(extra="ignore")

    content: str = Field(min_length=1, max_length=MAX_USER_TEXT_CHARS)


class CreateProposalRequest(BaseModel):
    """Body for ``POST /conversations/{id}/proposals``."""

    model_config = ConfigDict(extra="ignore")

    kind: str


class DecideProposalRequest(BaseModel):
    """Body for ``POST /proposals/{id}/decide``."""

    model_config = ConfigDict(extra="ignore")

    decision: str


@dataclass(frozen=True, slots=True)
class ConversationBriefView:
    """The §b ``ConversationBrief`` wire shape (all fields always present)."""

    question: str = ""
    findings: tuple[str, ...] = ()
    contradictions: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConversationView:
    """One conversation row; ``summary`` is always present (null in lists)."""

    id: str
    title: str
    status: str
    summary: str | None
    summary_through_seq: int
    brief: ConversationBriefView
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ConversationListView:
    """A clamped page for ``GET /conversations`` with effective paging echoed."""

    conversations: tuple[ConversationView, ...]
    limit: int
    offset: int


@dataclass(frozen=True, slots=True)
class ChatCitationView:
    """A stored/verified citation enriched at read time (contract §d.1).

    Enrichment reads the claim's current text/status/document; a claim that
    is gone at read time drops the citation from the view (never faked).
    """

    claim_id: str
    ref: str
    document_slug: str
    node_status: str
    text: str
    document_title: str
    source_uri: str


@dataclass(frozen=True, slots=True)
class MessageView:
    """One stored message; tier fields are null where the DB stores NULL."""

    id: str
    conversation_id: str
    seq: int
    role: str
    content: str
    turn_kind: str | None
    standalone_question: str | None
    tier: str | None
    tier_label: str | None
    sufficient: bool | None
    citations: tuple[ChatCitationView, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ChatTurnView:
    """The result of one posted turn: both new messages plus turn metadata."""

    conversation_id: str
    user_message: MessageView
    assistant_message: MessageView
    answer: str
    standalone_question: str
    tier: str
    tier_label: str
    sufficient: bool
    citations: tuple[ChatCitationView, ...]
    unverified_removed: int
    clarifying: bool
    shadow_cost_usd: float


@dataclass(frozen=True, slots=True)
class ProposalView:
    """A chat proposal wire view (no project_id on the wire, contract §e)."""

    id: str
    conversation_id: str
    kind: str
    status: str
    payload: dict[str, Any]
    applied_node_id: str | None
    created_at: datetime
    decided_at: datetime | None
