"""Database access for the compile lane.

All functions take an open ``psycopg.Connection`` using ``dict_row``.
Every query is project-scoped; every mutation runs through
``wikimind.db.with_writer_lock`` (the canonical single-writer lock).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.types.json import Json

from ..db.locks import with_writer_lock, writer_lock_held
from ..integrity.events import UNIT_COMMITTED, emit_event
from ..integrity.ledger import append_ledger_batch, batch_already_committed
from ..render.versions import materialize_version
from .errors import AmbiguousProjectError, ChannelDriftError, CompileError, ProjectNotFoundError
from .ids import (
    citation_node_slug,
    claim_id,
    edge_id,
    node_id,
    normalize_claim_text,
    slugify_entity,
)
from .models import ProposedEntity, ProposedRelation
from .prompts import COMPILE_PROMPT_VERSION
from .runstate import compile_run_guard

# Channel kinds in document order; used only to iterate units in a stable,
# deterministic sequence (L1 ordinals count per kind, not across the document).
KIND_RANK = {
    "title": 0,
    "abstract": 1,
    "section": 2,
    "table": 3,
    "figure_caption": 4,
    "reference": 5,
}

# The documents memo key describes what produced the channels.  Channel
# production is the deterministic Lane 1 parse, not an LLM call.
DOCUMENT_PROMPT_VERSION_PREFIX = "parse-v"
DOCUMENT_MODEL = "deterministic"
DOCUMENT_SCHEMA_VERSION = "v1"

UUID_TEXT_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

# edges.edge_type CHECK domain (schema contract); predicates outside it
# degrade to relates_to.
EDGE_TYPE_DOMAIN = {
    "relates_to",
    "part_of",
    "supports",
    "contradicts",
    "supersedes",
    "cites",
    "authored_by",
    "uses",
    "measured_by",
}


@dataclass(frozen=True, slots=True)
class ProjectRef:
    id: UUID
    name: str


@dataclass(frozen=True, slots=True)
class DocumentRow:
    id: UUID
    sha256: str
    source_uri: str


@dataclass(frozen=True, slots=True)
class Unit:
    """One addressable channel unit of one document."""

    document_id: UUID
    document_sha256: str
    channel_id: str
    kind: str
    ordinal: int
    raw_text: str

    @property
    def unit_key(self) -> tuple[UUID, str]:
        return (self.document_id, self.channel_id)


@dataclass(frozen=True, slots=True)
class NeighborhoodClaim:
    """An existing claim shown to WRITE, with the entity slugs it touches."""

    id: UUID
    text: str
    entities: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AcceptedClaim:
    """A candidate that passed every gate and is ready to commit."""

    text: str
    support_quote: str
    entities: tuple[ProposedEntity, ...]
    relations: tuple[ProposedRelation, ...]
    disposition: str  # "new" | "supersedes" | "contradicts"
    target_claim_id: UUID | None


@dataclass(frozen=True, slots=True)
class CommitCounts:
    claims: int = 0
    nodes_created: int = 0
    edges_created: int = 0
    node_versions: int = 0


def resolve_project(conn: psycopg.Connection, ref: str) -> ProjectRef:
    """Resolve a project by UUID or by unique name."""

    try:
        project_uuid = UUID(ref)
    except ValueError:
        rows = conn.execute(
            "SELECT id, name FROM projects WHERE name = %s ORDER BY id", (ref,)
        ).fetchall()
        if not rows:
            raise ProjectNotFoundError(f"no project named {ref!r}") from None
        if len(rows) > 1:
            ids = ", ".join(str(row["id"]) for row in rows)
            raise AmbiguousProjectError(
                f"project name {ref!r} is ambiguous; disambiguate by id: {ids}"
            ) from None
        row = rows[0]
        return ProjectRef(id=row["id"], name=row["name"])
    row = conn.execute("SELECT id, name FROM projects WHERE id = %s", (project_uuid,)).fetchone()
    if row is None:
        raise ProjectNotFoundError(f"no project with id {ref!r}")
    return ProjectRef(id=row["id"], name=row["name"])


def create_project(conn: psycopg.Connection, name: str) -> ProjectRef:
    row = conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id, name", (name,)
    ).fetchone()
    return ProjectRef(id=row["id"], name=row["name"])


def list_projects(conn: psycopg.Connection) -> list[ProjectRef]:
    rows = conn.execute("SELECT id, name FROM projects ORDER BY created_at, id").fetchall()
    return [ProjectRef(id=row["id"], name=row["name"]) for row in rows]


def document_memo_values(parsed: Any) -> tuple[str, str, str]:
    """Return the (prompt_version, model, schema_version) memo components."""

    return (
        f"{DOCUMENT_PROMPT_VERSION_PREFIX}{parsed.schema_version}",
        DOCUMENT_MODEL,
        DOCUMENT_SCHEMA_VERSION,
    )


def register_document(
    conn: psycopg.Connection,
    project_id: UUID,
    parsed: Any,
    source_uri: str,
) -> tuple[UUID, bool]:
    """Insert the documents row and its channels idempotently.

    Returns ``(document_id, created)``.  The memo key is the L1 memoization
    key from the schema contract; re-adding the same bytes with the same
    parser identities is a no-op.  Channel rows use the per-document primary
    key ``(id, document_id)`` from migration 002.
    """

    prompt_version, model, schema_version = document_memo_values(parsed)
    cursor = conn.execute(
        """
        INSERT INTO documents
            (project_id, sha256, source_uri, parser, prompt_version, model, schema_version)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (project_id, sha256, parser, prompt_version, model, schema_version)
        DO NOTHING
        """,
        (
            project_id,
            parsed.source_sha256,
            source_uri,
            parsed.parser,
            prompt_version,
            model,
            schema_version,
        ),
    )
    created = cursor.rowcount == 1
    row = conn.execute(
        """
        SELECT id FROM documents
        WHERE project_id = %s AND sha256 = %s AND parser = %s
          AND prompt_version = %s AND model = %s AND schema_version = %s
        """,
        (
            project_id,
            parsed.source_sha256,
            parsed.parser,
            prompt_version,
            model,
            schema_version,
        ),
    ).fetchone()
    document_id = row["id"]
    if not created:
        # The memo key is content, not path: a moved source keeps its
        # document row.  Keep source_uri current so removal-by-URI works.
        conn.execute(
            "UPDATE documents SET source_uri = %s "
            "WHERE id = %s AND project_id = %s AND source_uri <> %s",
            (source_uri, document_id, project_id, source_uri),
        )

    _sync_channels(conn, project_id, document_id, parsed, source_uri)
    return document_id, created


def _channel_snapshot(
    conn: psycopg.Connection, project_id: UUID, document_id: UUID
) -> dict[str, tuple[str, int, str]]:
    """The stored channels of one document as ``id -> (kind, ordinal, text)``."""

    rows = conn.execute(
        """
        SELECT id, kind, ordinal, raw_text FROM channels
        WHERE project_id = %s AND document_id = %s
        """,
        (project_id, document_id),
    ).fetchall()
    return {row["id"]: (row["kind"], row["ordinal"], row["raw_text"]) for row in rows}


def _parsed_channels(parsed: Any) -> dict[str, tuple[str, int, str]]:
    """The freshly parsed channels in the same shape as ``_channel_snapshot``.

    Duplicate channel ids (same kind and normalized text at different
    ordinals) keep the first occurrence, matching the ``ON CONFLICT DO
    NOTHING`` insertion order in the database.
    """

    channels: dict[str, tuple[str, int, str]] = {}
    for channel in parsed.channels:
        channels.setdefault(channel.channel_id, (channel.kind.value, channel.ordinal, channel.text))
    return channels


def _insert_channels(
    conn: psycopg.Connection, project_id: UUID, document_id: UUID, parsed: Any
) -> None:
    """Insert the parsed channel rows idempotently."""

    for channel in parsed.channels:
        conn.execute(
            """
            INSERT INTO channels (id, project_id, document_id, kind, ordinal, raw_text)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (id, document_id) DO NOTHING
            """,
            (
                channel.channel_id,
                project_id,
                document_id,
                channel.kind.value,
                channel.ordinal,
                channel.text,
            ),
        )


def _sync_channels(
    conn: psycopg.Connection,
    project_id: UUID,
    document_id: UUID,
    parsed: Any,
    source_uri: str,
) -> None:
    """Insert channels idempotently, or reconcile a changed parse.

    Re-parsing the same bytes under the same parser identity can yield a
    different channel set after a parser upgrade.  Blindly inserting the new
    set would keep the old channels and compile both.  The policy:

    * identical sets -- no-op (the common re-add path);
    * changed set, no claims -- replace the channels transactionally.  The
      caller MUST hold the canonical writer lock, and the replacement takes
      the run guard so it cannot race an in-flight compile that is
      processing the old channels.  ``compile_units`` markers are left
      untouched: they are unit short-circuit state keyed by channel content,
      and deleting one while its ``UNIT_COMMITTED`` event survives (events are
      append-only) would let a later recompile skip its ledger batch;
    * changed set, claims exist -- refuse loudly.  Claims reference channels
      through ``(channel_id, document_id) ON DELETE CASCADE``; replacing the
      channels would silently delete the claims.  A new project (or a future
      parser generation that versions channels) is the way forward.

    Never silently accumulate two channel generations.
    """

    stored = _channel_snapshot(conn, project_id, document_id)
    fresh = _parsed_channels(parsed)
    if stored == fresh:
        return

    if not stored:
        # First registration (or a document row that never got channels):
        # nothing to reconcile, and no claims can exist without channels.
        _insert_channels(conn, project_id, document_id, parsed)
        return

    has_claims = conn.execute(
        "SELECT 1 FROM claims WHERE project_id = %s AND document_id = %s LIMIT 1",
        (project_id, document_id),
    ).fetchone()
    if has_claims is not None:
        raise ChannelDriftError(
            f"document {document_id} ({source_uri}) re-parsed to different channels "
            f"({len(stored)} stored, {len(fresh)} parsed) while claims already reference "
            "them; replacing the channels would cascade-delete those claims. Register "
            "the new parse in a new project, or wait for a parser generation that "
            "versions channels."
        )
    if not writer_lock_held(conn, project_id):
        raise RuntimeError(
            f"_sync_channels replaces channels for {document_id} and requires the "
            f"project writer lock for {project_id}; wrap the call in "
            "wikimind.db.with_writer_lock"
        )

    with compile_run_guard(conn, project_id):
        conn.execute(
            "DELETE FROM channels WHERE project_id = %s AND document_id = %s",
            (project_id, document_id),
        )
        _insert_channels(conn, project_id, document_id, parsed)


def list_documents(conn: psycopg.Connection, project_id: UUID) -> list[DocumentRow]:
    rows = conn.execute(
        "SELECT id, sha256, source_uri FROM documents WHERE project_id = %s ORDER BY id",
        (project_id,),
    ).fetchall()
    return [
        DocumentRow(id=row["id"], sha256=row["sha256"], source_uri=row["source_uri"])
        for row in rows
    ]


def list_units(
    conn: psycopg.Connection, project_id: UUID, document_id: UUID | None = None
) -> list[Unit]:
    """All channel units of the project (or one document), in stable order."""

    query = sql.SQL(
        """
        SELECT d.id AS document_id, d.sha256 AS document_sha256,
               c.id AS channel_id, c.kind, c.ordinal, c.raw_text
        FROM channels c
        JOIN documents d ON d.id = c.document_id
        WHERE d.project_id = %s
        """
    )
    params: list[Any] = [project_id]
    if document_id is not None:
        query += sql.SQL(" AND d.id = %s")
        params.append(document_id)
    rows = conn.execute(query, params).fetchall()
    units = [
        Unit(
            document_id=row["document_id"],
            document_sha256=row["document_sha256"],
            channel_id=row["channel_id"],
            kind=row["kind"],
            ordinal=row["ordinal"],
            raw_text=row["raw_text"],
        )
        for row in rows
    ]
    units.sort(key=lambda unit: (unit.document_id, KIND_RANK.get(unit.kind, 99), unit.ordinal))
    return units


def compiled_unit_keys(
    conn: psycopg.Connection, project_id: UUID, compile_version: str
) -> set[tuple[UUID, str]]:
    """Unit-level short-circuit state: (document_id, channel_id) already done."""

    rows = conn.execute(
        """
        SELECT document_id, channel_id FROM compile_units
        WHERE project_id = %s AND compile_version = %s
        """,
        (project_id, compile_version),
    ).fetchall()
    return {(row["document_id"], row["channel_id"]) for row in rows}


def known_claim_texts(conn: psycopg.Connection, project_id: UUID) -> set[str]:
    """Normalized texts of all existing claims — the dedup pre-filter set."""

    rows = conn.execute("SELECT text FROM claims WHERE project_id = %s", (project_id,)).fetchall()
    return {normalize_claim_text(row["text"]) for row in rows}


def fetch_neighborhood(
    conn: psycopg.Connection,
    project_id: UUID,
    entity_slugs: list[str],
    limit: int,
) -> list[NeighborhoodClaim]:
    """Existing claims that touch any of the given entity slugs (SQL only).

    A claim touches a slug when one of its provenance edges is incident to a
    node with that slug.  No pgvector here: semantic neighborhoods arrive
    with the index lane, after Gate B.
    """

    if not entity_slugs or limit <= 0:
        return []
    rows = conn.execute(
        """
        SELECT c.id, c.text, matched.entities
        FROM claims c
        JOIN (
            SELECT es.claim_id, array_agg(DISTINCT n.slug) AS entities
            FROM edge_sources es
            JOIN edges e ON e.id = es.edge_id
            JOIN nodes n ON n.id IN (e.src_node, e.dst_node)
            WHERE n.project_id = es.project_id AND n.slug = ANY(%s)
            GROUP BY es.claim_id
        ) matched ON matched.claim_id = c.id
        WHERE c.project_id = %s
        ORDER BY c.id
        LIMIT %s
        """,
        (entity_slugs, project_id, limit),
    ).fetchall()
    return [
        NeighborhoodClaim(
            id=row["id"],
            text=row["text"],
            entities=tuple(row["entities"] or ()),
        )
        for row in rows
    ]


def claim_entity_slugs(conn: psycopg.Connection, project_id: UUID, claim: UUID) -> set[str]:
    """Entity/concept slugs a claim touches via its provenance edges."""

    rows = conn.execute(
        """
        SELECT DISTINCT n.slug
        FROM edge_sources es
        JOIN edges e ON e.id = es.edge_id
        JOIN nodes n ON n.id IN (e.src_node, e.dst_node)
        WHERE es.claim_id = %s AND es.project_id = %s
          AND n.project_id = %s AND n.node_type IN ('entity', 'concept')
        """,
        (claim, project_id, project_id),
    ).fetchall()
    return {row["slug"] for row in rows}


def parse_target_claim_id(raw: str | None) -> UUID | None:
    """Normalize a WRITE ``target_claim_id`` ("claim:<uuid>" or bare uuid)."""

    if not raw:
        return None
    text = raw.strip().lower()
    prefix = "claim:"
    text = text.removeprefix(prefix)
    if len(text) != 36 or text[8] != "-" or text[13] != "-" or text[18] != "-" or text[23] != "-":
        return None
    try:
        return UUID(text)
    except ValueError:
        return None


def entity_slugs_for(entities: list[ProposedEntity] | tuple[ProposedEntity, ...]) -> list[str]:
    """Slugify proposed entities, preserving first-seen order, skipping blanks."""

    slugs: list[str] = []
    for entity in entities:
        slug = slugify_entity(entity.name)
        if slug and slug not in slugs:
            slugs.append(slug)
    return slugs


def _unescape_quoted(text: str) -> str:
    """Undo the XML escaping applied when text was embedded in a prompt block.

    The analyze/write stages return quotes that may have been escaped by the
    untrusted-channel wrapper (``&lt;``, ``&gt;``, ``&amp;``).  Anchoring and
    span location must see the same unescaped string or an accepted claim can
    store ``basis="not_found"``.
    """

    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def locate_span(raw_text: str, quote: str) -> dict[str, Any]:
    """Locate ``quote`` inside ``raw_text`` for the claim's anchor_span."""

    unescaped = _unescape_quoted(quote)
    index = raw_text.find(unescaped)
    if index >= 0:
        return {"start": index, "end": index + len(unescaped), "basis": "raw"}
    normalized_raw = normalize_claim_text(raw_text)
    normalized_quote = normalize_claim_text(unescaped)
    normalized_index = normalized_raw.find(normalized_quote)
    if normalized_index >= 0:
        return {
            "start": normalized_index,
            "end": normalized_index + len(normalized_quote),
            "basis": "normalized",
        }
    return {"start": None, "end": None, "basis": "not_found"}


def is_anchored(raw_text: str, quote: str) -> bool:
    """True when the (D4-unescaped) quote is a verbatim substring of the unit."""

    unescaped = _unescape_quoted(quote)
    normalized_quote = normalize_claim_text(unescaped)
    if not normalized_quote:
        return False
    return normalized_quote in normalize_claim_text(raw_text)


BLOCKED_NODE_STATUSES = ("archived", "retracted")


def _reuse_node(
    conn: psycopg.Connection,
    project_id: UUID,
    row: Any,
    node_type: str,
    slug: str,
) -> tuple[UUID, bool]:
    """Apply the existing-node rules; return ``(node_id, changed)``."""

    if row["status"] in BLOCKED_NODE_STATUSES:
        raise CompileError(
            f"node {slug!r} is {row['status']}; refusing to attach new claims to a "
            "tombstoned node. Restore it with SQL (UPDATE nodes SET status = "
            "'active') or merge it manually -- node_redirects has no application "
            "write path yet -- before recompiling this source, or register the "
            "source in a new project."
        )
    if node_type == "concept" and row["node_type"] == "entity":
        # One-way refinement: a later claim may classify a generic entity as
        # a concept, never the reverse, and never another node type (memory,
        # citation, ...) even if a slug collides.  The nodes row is mutable
        # metadata; the rendered history stays append-only in node_versions.
        conn.execute(
            "UPDATE nodes SET node_type = 'concept' WHERE id = %s AND project_id = %s",
            (row["id"], project_id),
        )
        return row["id"], True
    return row["id"], False


def _get_or_create_node(
    conn: psycopg.Connection,
    project_id: UUID,
    slug: str,
    node_type: str,
    created_counter: list[int],
) -> tuple[UUID, bool]:
    """Resolve or create a node; return ``(node_id, changed)``.

    ``changed`` is True when the node was created or its type was upgraded,
    i.e. when its rendered text may differ.  Archived/retracted nodes are
    tombstones: new claims are never attached to them (that would hide the
    claims from answers, or resurrect the tombstone), so this refuses loudly.
    """

    row = conn.execute(
        "SELECT id, node_type, status FROM nodes WHERE project_id = %s AND slug = %s",
        (project_id, slug),
    ).fetchone()
    if row is not None:
        return _reuse_node(conn, project_id, row, node_type, slug)
    new_id = node_id(project_id=project_id, slug=slug)
    cursor = conn.execute(
        """
        INSERT INTO nodes (id, project_id, slug, node_type)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (project_id, slug) DO NOTHING
        """,
        (new_id, project_id, slug, node_type),
    )
    row = conn.execute(
        "SELECT id, node_type, status FROM nodes WHERE project_id = %s AND slug = %s",
        (project_id, slug),
    ).fetchone()
    if cursor.rowcount == 1:
        created_counter[0] += 1
        return row["id"], True
    # A concurrent writer created the row between our two statements.  The
    # caller holds the writer lock, so this is only a safety net.
    return _reuse_node(conn, project_id, row, node_type, slug)


def _insert_edge(
    conn: psycopg.Connection,
    project_id: UUID,
    src_node: UUID,
    dst_node: UUID,
    edge_type: str,
    claim: UUID,
    extra_sources: tuple[UUID, ...] = (),
    created_counter: list[int] | None = None,
    job_id: UUID | None = None,
) -> bool:
    """Insert one edge plus its claim-level provenance; return changed flag.

    ``changed`` is True when the edge or any of its ``edge_sources`` rows was
    actually inserted, i.e. when the rendered text of either endpoint may
    differ.
    """

    edge_uuid = edge_id(
        project_id=project_id, src_node=src_node, dst_node=dst_node, edge_type=edge_type
    )
    cursor = conn.execute(
        """
        INSERT INTO edges (id, project_id, src_node, dst_node, edge_type, created_by_job)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (project_id, src_node, dst_node, edge_type) DO NOTHING
        """,
        (edge_uuid, project_id, src_node, dst_node, edge_type, job_id),
    )
    changed = cursor.rowcount == 1
    if changed and created_counter is not None:
        created_counter[0] += 1
    for source_claim in (claim, *extra_sources):
        source_cursor = conn.execute(
            """
            INSERT INTO edge_sources (project_id, edge_id, claim_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (edge_id, claim_id) DO NOTHING
            """,
            (project_id, edge_uuid, source_claim),
        )
        changed = changed or source_cursor.rowcount == 1
    return changed


def _node_type_for_entity(entity_type: str) -> str:
    """Map a proposed entity type onto the nodes.node_type domain."""

    return "concept" if entity_type == "concept" else "entity"


def commit_unit(
    conn: psycopg.Connection,
    *,
    project_id: UUID,
    unit: Unit,
    accepted: list[AcceptedClaim],
    compile_version: str = COMPILE_PROMPT_VERSION,
    run_id: UUID | None = None,
    job_id: UUID | None = None,
) -> CommitCounts:
    """Commit one unit's accepted claims under the canonical writer lock.

    One transaction inserts: the document's citation node (per D2, one
    reference node per document), entity/concept nodes, mention and relation
    edges with claim-level provenance, supersedes/contradicts disposition
    edges, the claims themselves, one node version per touched node whose
    rendered content changed (Governance Ruling 14; version 1 in the same
    transaction that creates a node), and the compile_units marker that makes
    re-runs skip this unit.  An empty ``accepted`` list still writes the
    marker so an all-rejected unit is never reprocessed.

    Claims and edges record ``created_by_job`` when the run has a job row.
    """

    created_nodes: list[int] = [0]
    created_edges: list[int] = [0]
    touched_nodes: set[UUID] = set()
    # Nodes whose render inputs actually changed in this unit.  Materializing
    # a node that cannot have changed would cost ~6 queries for nothing.
    changed_nodes: set[UUID] = set()
    claim_uuids: list[UUID] = []
    ledger_entries: list[tuple[UUID, UUID]] = []
    with with_writer_lock(project_id, conn):
        citation_slug = citation_node_slug(unit.document_sha256)
        citation_node, citation_changed = _get_or_create_node(
            conn, project_id, citation_slug, "citation", created_nodes
        )
        touched_nodes.add(citation_node)
        if citation_changed:
            changed_nodes.add(citation_node)
        conn.execute(
            """
            INSERT INTO node_sources (project_id, node_id, document_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (node_id, document_id) DO NOTHING
            """,
            (project_id, citation_node, unit.document_id),
        )

        for accepted_claim in accepted:
            claim_uuid = claim_id(
                project_id=project_id,
                document_id=unit.document_id,
                channel_id=unit.channel_id,
                claim_text=accepted_claim.text,
                compile_version=compile_version,
            )
            claim_uuids.append(claim_uuid)
            claim_cursor = conn.execute(
                """
                INSERT INTO claims
                    (id, project_id, citation_node_id, channel_id, document_id,
                     anchor_quote, anchor_span, text, created_by_job)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    claim_uuid,
                    project_id,
                    citation_node,
                    unit.channel_id,
                    unit.document_id,
                    accepted_claim.support_quote,
                    Json(locate_span(unit.raw_text, accepted_claim.support_quote)),
                    accepted_claim.text,
                    job_id,
                ),
            )
            if claim_cursor.rowcount == 1:
                # A new claim citing the node changes the node's render.
                changed_nodes.add(citation_node)

            slugs = entity_slugs_for(accepted_claim.entities)
            slug_to_node: dict[str, UUID] = {}
            for slug in slugs:
                proposed_type = next(
                    (
                        entity.type
                        for entity in accepted_claim.entities
                        if slugify_entity(entity.name) == slug
                    ),
                    "other",
                )
                node_uuid, node_changed = _get_or_create_node(
                    conn, project_id, slug, _node_type_for_entity(proposed_type), created_nodes
                )
                slug_to_node[slug] = node_uuid
                touched_nodes.add(node_uuid)
                if node_changed:
                    changed_nodes.add(node_uuid)
                conn.execute(
                    """
                    INSERT INTO node_sources (project_id, node_id, document_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (node_id, document_id) DO NOTHING
                    """,
                    (project_id, node_uuid, unit.document_id),
                )
                # The citation node's mention edge carries claim-level
                # provenance for every entity the claim proposes.
                if _insert_edge(
                    conn,
                    project_id,
                    citation_node,
                    node_uuid,
                    "relates_to",
                    claim_uuid,
                    created_counter=created_edges,
                    job_id=job_id,
                ):
                    changed_nodes.update((citation_node, node_uuid))
            # The claim ledger is append-only and hash-chained; each accepted
            # claim block is attached to the L2 nodes it mentions (the citation
            # node stands in for a claim with no extracted entities).
            if slug_to_node:
                ledger_entries.extend((node, claim_uuid) for node in slug_to_node.values())
            else:
                ledger_entries.append((citation_node, claim_uuid))

            for relation in accepted_claim.relations:
                subject_slug = slugify_entity(relation.subject)
                object_slug = slugify_entity(relation.object)
                # Relations to literal values (quantities, dates) never become
                # graph edges: both ends must be entities of this claim.
                if subject_slug not in slug_to_node or object_slug not in slug_to_node:
                    continue
                predicate = relation.predicate.strip().lower()
                if predicate not in EDGE_TYPE_DOMAIN:
                    predicate = "relates_to"
                if _insert_edge(
                    conn,
                    project_id,
                    slug_to_node[subject_slug],
                    slug_to_node[object_slug],
                    predicate,
                    claim_uuid,
                    created_counter=created_edges,
                    job_id=job_id,
                ):
                    changed_nodes.update((slug_to_node[subject_slug], slug_to_node[object_slug]))

            if accepted_claim.disposition in ("supersedes", "contradicts"):
                target_node = conn.execute(
                    "SELECT citation_node_id FROM claims WHERE id = %s AND project_id = %s",
                    (accepted_claim.target_claim_id, project_id),
                ).fetchone()
                if target_node is not None:
                    touched_nodes.add(target_node["citation_node_id"])
                    if _insert_edge(
                        conn,
                        project_id,
                        citation_node,
                        target_node["citation_node_id"],
                        accepted_claim.disposition,
                        claim_uuid,
                        extra_sources=(accepted_claim.target_claim_id,),
                        created_counter=created_edges,
                        job_id=job_id,
                    ):
                        changed_nodes.update((citation_node, target_node["citation_node_id"]))

        conn.execute(
            """
            INSERT INTO compile_units (project_id, document_id, channel_id, compile_version, run_id)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (document_id, channel_id, compile_version) DO NOTHING
            """,
            (project_id, unit.document_id, unit.channel_id, compile_version, run_id),
        )

        # Append this commit batch to the project's hash-chained claim ledger.
        # One derived anchor block per batch, then one claim block per accepted
        # claim; the anchor's node is the document's citation node.  A retried
        # commit skips BOTH the batch and its audit event, so no phantom anchor
        # or duplicate UNIT_COMMITTED event is written (G5).
        unit_marker = {
            "document_id": str(unit.document_id),
            "channel_id": unit.channel_id,
            "compile_version": compile_version,
        }
        if not batch_already_committed(
            conn, project_id, citation_node, ledger_entries, **unit_marker
        ):
            ledger_block_ids = append_ledger_batch(
                conn, project_id, citation_node, ledger_entries, **unit_marker
            )
            emit_event(
                conn,
                project_id,
                UNIT_COMMITTED,
                {
                    "run_id": None if run_id is None else str(run_id),
                    "document_id": str(unit.document_id),
                    "document_sha256": unit.document_sha256,
                    "channel_id": unit.channel_id,
                    "compile_version": compile_version,
                    "claim_ids": [str(claim) for claim in claim_uuids],
                    "touched_nodes": [str(node) for node in sorted(touched_nodes)],
                    "ledger_block_ids": [str(block_id) for block_id in ledger_block_ids],
                    "counts": {
                        "claims": len(accepted),
                        "nodes_created": created_nodes[0],
                        "edges_created": created_edges[0],
                    },
                },
            )

        # Governance Ruling 14: every touched node leaves this transaction
        # with a current node version.  Rendering reads the rows just written
        # in this transaction, so the text is the same one backfill would
        # produce.  A node whose rendered content changed across units gets
        # version n+1 appended here (versions are append-only); unchanged
        # nodes are no-ops.  Only nodes whose render inputs actually changed
        # are materialized: re-rendering an untouched node costs ~6 queries
        # and can only return "unchanged".  Legacy nodes with no current
        # version are the exception: touching one must repair it even when
        # nothing else changed.
        if touched_nodes:
            for row in conn.execute(
                "SELECT id FROM nodes WHERE project_id = %s AND id = ANY(%s) "
                "AND current_version_id IS NULL",
                (project_id, list(touched_nodes)),
            ).fetchall():
                changed_nodes.add(row["id"])

        node_versions = 0
        for changed in sorted(changed_nodes):
            if materialize_version(conn, project_id, changed) != "unchanged":
                node_versions += 1

    return CommitCounts(
        claims=len(accepted),
        nodes_created=created_nodes[0],
        edges_created=created_edges[0],
        node_versions=node_versions,
    )
