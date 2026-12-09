"""Typed read-model shapes returned by :mod:`wikimind.serve`.

Every model is a frozen dataclass so the library surface is stable to
introspect and ``--json`` output is a pure function of the fields (the CLI
serializes them in declaration order).  Ids stay ``UUID`` objects, timestamps
stay timezone-aware ``datetime`` objects; the CLI owns wire formatting.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Generic, TypeVar
from uuid import UUID

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class ProjectOverview:
    """Cheap project-wide counts plus the most recent activity timestamp."""

    project_id: UUID
    project_name: str
    node_counts_by_type: dict[str, int]
    node_counts_by_status: dict[str, int]
    document_count: int
    claim_count: int
    edge_count: int
    last_activity: datetime | None


@dataclass(frozen=True, slots=True)
class TopClaim:
    """One progressive-disclosure claim snippet on a node card."""

    claim_id: UUID
    ref: str
    text: str


@dataclass(frozen=True, slots=True)
class SourceDocumentRef:
    """One document supporting a node, without exposing its full digest."""

    slug: str
    sha256_prefix: str


@dataclass(frozen=True, slots=True)
class NodeCard:
    """The progressive-disclosure unit: enough to decide whether to read on."""

    project_id: UUID
    slug: str
    node_type: str
    status: str
    title: str
    description: str
    claim_count: int
    top_claims: tuple[TopClaim, ...]
    source_documents: tuple[SourceDocumentRef, ...]
    trust: str
    current_version: int | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class PageClaim:
    """One claim attached to a node, in deterministic page order."""

    claim_id: UUID
    ref: str
    text: str
    document_slug: str
    position: int | None
    block_type: str | None


@dataclass(frozen=True, slots=True)
class EdgeRecord:
    """One typed edge incident to a node, with its claim-level provenance."""

    edge_id: UUID
    edge_type: str
    direction: str
    other_slug: str
    source_claim_ids: tuple[UUID, ...]
    source_documents: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Page(Generic[T]):
    """One deterministic page of a larger ordered result set."""

    items: tuple[T, ...]
    total: int
    limit: int
    offset: int
    has_more: bool


@dataclass(frozen=True, slots=True)
class NodePage:
    """The full read of one node: current version, claims, and edges.

    ``claims``/``edges`` are ``None`` when the caller did not request them,
    which is distinct from an empty page.
    """

    project_id: UUID
    slug: str
    node_type: str
    status: str
    current_version: int | None
    rendered_text: str | None
    claims: Page[PageClaim] | None
    edges: Page[EdgeRecord] | None


@dataclass(frozen=True, slots=True)
class ClaimDetail:
    """One claim with its passage, source document, and trust signals."""

    project_id: UUID
    claim_id: UUID
    ref: str
    text: str
    anchor_quote: str
    anchor_span: dict[str, object]
    document_id: UUID
    document_slug: str
    source_uri: str
    channel_id: str
    channel_kind: str
    channel_ordinal: int
    citation_node_slug: str
    node_status: str
    trust: str


@dataclass(frozen=True, slots=True)
class NodeSummary:
    """One row of the cheap node listing (no claims, no rendered text)."""

    node_id: UUID
    slug: str
    node_type: str
    status: str
    current_version: int | None
    created_at: datetime
