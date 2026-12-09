"""Read-only, project-scoped projections over the compiled wiki.

This is the read surface ``PROJECT.md`` §10.2 calls progressive disclosure:
a caller reads the cheap projection first (``list_nodes`` /
``project_overview`` / ``node_card``) and loads full bodies only for the
nodes it selected (``node_page`` / ``claim_detail``).

Every function:

* validates that the project row exists and raises :class:`NotFoundError`
  when it does not;
* filters every query by ``project_id`` (and pins every joined relation to
  the same project), so a malformed cross-project row can never leak;
* issues only ``SELECT`` statements (a read-only test enforces it);
* orders results deterministically, with explicit tie-breakers.

There is no claim-level retrieval score in the schema: claims are not
embedded, and the QA path drops the score it computes internally.  The card
and page therefore order claims by the ledger's ``position`` (the canonical
per-node order) and fall back to the claim id for claims that are attached
only through ``claims.citation_node_id``.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

import psycopg

from ..compile.graph import ProjectRef
from ..compile.graph import resolve_project as _canonical_resolve_project
from ..index.retrieve import NODE_STATUSES
from ..qa.pipeline import document_slug
from ..qa.prompts import claim_ref
from .errors import InvalidRequestError, NotFoundError
from .models import (
    ClaimDetail,
    EdgeRecord,
    NodeCard,
    NodePage,
    NodeSummary,
    Page,
    PageClaim,
    ProjectOverview,
    SourceDocumentRef,
    TopClaim,
)

# Frozen schema domain (nodes.node_type CHECK).
NODE_TYPES = ("citation", "entity", "concept", "synthetic", "memory")

DESCRIPTION_MAX_CHARS = 160
TITLE_MAX_CHARS = 80
SNIPPET_MAX_CHARS = 200
SHA256_PREFIX_CHARS = 12

DEFAULT_TOP_CLAIMS = 5
DEFAULT_PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 1000


def _val(row: object, key: str, index: int) -> object:
    """Read one column under either psycopg row factory (dict or tuple)."""

    return row[key] if isinstance(row, dict) else row[index]  # type: ignore[index]


def resolve_project(conn: psycopg.Connection, ref: str) -> ProjectRef:
    """Resolve a project name or UUID to its canonical id and name.

    Delegates to the canonical public helper ``wikimind.compile.graph``
    rather than growing a third implementation; its typed errors
    (``ProjectNotFoundError``, ``AmbiguousProjectError``) surface unchanged.
    """

    return _canonical_resolve_project(conn, ref)


def _require_project(conn: psycopg.Connection, project_id: UUID) -> str:
    """Return the project's display name, or raise :class:`NotFoundError`."""

    row = conn.execute("SELECT name FROM projects WHERE id = %s", (project_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"project {project_id} not found")
    return str(_val(row, "name", 0))


def _check_page(limit: int | None, offset: int) -> None:
    if limit is not None:
        if limit < 1:
            raise InvalidRequestError("limit must be positive")
        if limit > MAX_PAGE_LIMIT:
            raise InvalidRequestError(f"limit must be at most {MAX_PAGE_LIMIT}")
    if offset < 0:
        raise InvalidRequestError("offset must not be negative")


def _page_clause(limit: int | None) -> str:
    return "" if limit is None else "LIMIT %s OFFSET %s"


def _page_params(limit: int | None, offset: int) -> tuple[int, ...]:
    return () if limit is None else (limit, offset)


def _clip(text: str, limit: int) -> str:
    """Collapse whitespace and clip to ``limit`` chars, never splitting a word."""

    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    clipped = collapsed[: limit - 1].rstrip()
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    return clipped + "…"


def derive_title(slug: str) -> str:
    """Humanized display title from the stable slug.

    ``nodes`` has no ``title`` column (``PROJECT.md`` invariant 2 is not
    representable in the implemented schema), so the title is derived from
    the identity that does exist: the last slug segment, split on ``-``/``_``
    and capitalized word by word.  It never depends on mutable content.
    """

    tail = slug.rsplit("/", 1)[-1]
    words = [word for word in tail.replace("_", "-").split("-") if word]
    title = " ".join(word[:1].upper() + word[1:] for word in words) or slug
    return _clip(title, TITLE_MAX_CHARS)


def derive_description(claim_texts: Sequence[str], *, fallback: str) -> str:
    """Deterministic description of at most :data:`DESCRIPTION_MAX_CHARS`.

    The first claim in the node's canonical order is the description; with
    no claims the title stands in.  It is a display projection, not new
    knowledge: nothing is generated and no model is called.
    """

    if not claim_texts:
        return _clip(fallback, DESCRIPTION_MAX_CHARS)
    return _clip(claim_texts[0], DESCRIPTION_MAX_CHARS)


def trust_tier(*, status: str, source_count: int, contradiction_count: int) -> str:
    """Minimal documented trust projection (``PROJECT.md`` §12 subset).

    The full tier is "derived from source credibility + verified +
    corroboration count", but the implemented schema stores none of the
    first two: there is no ``verified`` column and no credibility field.
    This subset therefore uses only what is stored:

    ===========================================  =======
    condition                                    tier
    ===========================================  =======
    ``status`` is ``archived`` or ``retracted``    low
    at least one incident ``contradicts`` edge     low
    at least two distinct source documents         medium
    otherwise                                      low
    ===========================================  =======

    ``high`` is reserved and currently unreachable: it requires the
    verification signal the schema does not store.  The lane that adds
    ``verified``/credibility data (P10) should replace this function, not
    fork it.
    """

    if status in ("archived", "retracted"):
        return "low"
    if contradiction_count > 0:
        return "low"
    if source_count >= 2:
        return "medium"
    return "low"


def _node_row(conn: psycopg.Connection, project_id: UUID, slug: str) -> dict | tuple:
    """One node with its current version joined in, or :class:`NotFoundError`.

    Column order: id, slug, node_type, status, created_at, version,
    rendered_text (the last two are NULL for an unversioned node).
    """

    row = conn.execute(
        """
        SELECT n.id, n.slug, n.node_type, n.status, n.created_at,
               nv.version, nv.rendered_text
        FROM nodes n
        LEFT JOIN node_versions nv
          ON nv.id = n.current_version_id AND nv.project_id = n.project_id
        WHERE n.project_id = %s AND n.slug = %s
        """,
        (project_id, slug),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"node {slug!r} not found in project {project_id}")
    return row


def _attached_claims(
    conn: psycopg.Connection,
    project_id: UUID,
    node_id: UUID,
    *,
    limit: int | None,
    offset: int = 0,
) -> tuple[list[dict | tuple], int]:
    """Claims attached to one node, in canonical order, plus the total.

    A claim is attached when it is part of the node's claim ledger or when it
    cites the node as its citation node (the L1 reference case).  Ordering is
    ``(ledger position, claim id)`` with ledger-less claims last; since no
    claim-level retrieval score exists, that is the documented deterministic
    substitute.  Fetching is a fixed two queries regardless of page size.
    """

    where = """
        FROM claims c
        LEFT JOIN ledger_blocks lb
          ON lb.claim_id = c.id AND lb.project_id = c.project_id AND lb.node_id = %s
        WHERE c.project_id = %s
          AND (c.citation_node_id = %s OR lb.id IS NOT NULL)
    """
    total_row = conn.execute(f"SELECT count(*) {where}", (node_id, project_id, node_id)).fetchone()
    total = int(_val(total_row, "count", 0)) if total_row is not None else 0
    rows = conn.execute(
        f"""
        SELECT c.id, c.text, d.source_uri, lb.position, lb.block_type
        FROM claims c
        JOIN documents d ON d.id = c.document_id AND d.project_id = c.project_id
        LEFT JOIN ledger_blocks lb
          ON lb.claim_id = c.id AND lb.project_id = c.project_id AND lb.node_id = %s
        WHERE c.project_id = %s
          AND (c.citation_node_id = %s OR lb.id IS NOT NULL)
        ORDER BY (lb.position IS NULL), lb.position, c.id
        {_page_clause(limit)}
        """,
        (node_id, project_id, node_id, *_page_params(limit, offset)),
    ).fetchall()
    return list(rows), total


def _source_rows(conn: psycopg.Connection, project_id: UUID, node_id: UUID) -> list[dict | tuple]:
    return list(
        conn.execute(
            """
            SELECT d.source_uri, d.sha256
            FROM node_sources ns
            JOIN documents d ON d.id = ns.document_id AND d.project_id = ns.project_id
            WHERE ns.project_id = %s AND ns.node_id = %s
            ORDER BY d.source_uri, d.id
            """,
            (project_id, node_id),
        ).fetchall()
    )


def _contradiction_count(conn: psycopg.Connection, project_id: UUID, node_id: UUID) -> int:
    row = conn.execute(
        """
        SELECT count(*) AS n FROM edges
        WHERE project_id = %s AND edge_type = 'contradicts'
          AND (src_node = %s OR dst_node = %s)
        """,
        (project_id, node_id, node_id),
    ).fetchone()
    return int(_val(row, "n", 0)) if row is not None else 0


def project_overview(conn: psycopg.Connection, project_id: UUID) -> ProjectOverview:
    """Counts by node type/status, documents, claims, edges, last activity.

    One scalar query plus two grouped counts; every count is a plain
    aggregate over project-scoped rows.  ``last_activity`` is the latest of
    the project's creation, its documents' ingest time, and its event log
    (the event log is empty until the integrity lane activates it, Ruling 17,
    so the other two keep the value meaningful).
    """

    name = _require_project(conn, project_id)
    row = conn.execute(
        """
        SELECT p.created_at,
               (SELECT count(*) FROM documents d WHERE d.project_id = p.id) AS document_count,
               (SELECT count(*) FROM claims c WHERE c.project_id = p.id) AS claim_count,
               (SELECT count(*) FROM edges e WHERE e.project_id = p.id) AS edge_count,
               (SELECT max(ev.created_at) FROM events ev WHERE ev.project_id = p.id)
                   AS last_event,
               (SELECT max(d.ingested_at) FROM documents d WHERE d.project_id = p.id)
                   AS last_ingest
        FROM projects p
        WHERE p.id = %s
        """,
        (project_id,),
    ).fetchone()
    assert row is not None  # _require_project proved it
    activity = [
        value
        for value in (
            _val(row, "created_at", 0),
            _val(row, "last_event", 4),
            _val(row, "last_ingest", 5),
        )
        if value is not None
    ]

    by_type = {node_type: 0 for node_type in NODE_TYPES}
    for type_row in conn.execute(
        "SELECT node_type, count(*) AS n FROM nodes WHERE project_id = %s "
        "GROUP BY node_type ORDER BY node_type",
        (project_id,),
    ).fetchall():
        by_type[str(_val(type_row, "node_type", 0))] = int(_val(type_row, "n", 1))
    by_status = {status: 0 for status in NODE_STATUSES}
    for status_row in conn.execute(
        "SELECT status, count(*) AS n FROM nodes WHERE project_id = %s "
        "GROUP BY status ORDER BY status",
        (project_id,),
    ).fetchall():
        by_status[str(_val(status_row, "status", 0))] = int(_val(status_row, "n", 1))

    return ProjectOverview(
        project_id=project_id,
        project_name=name,
        node_counts_by_type=by_type,
        node_counts_by_status=by_status,
        document_count=int(_val(row, "document_count", 1)),
        claim_count=int(_val(row, "claim_count", 2)),
        edge_count=int(_val(row, "edge_count", 3)),
        last_activity=max(activity) if activity else None,
    )


def node_card(
    conn: psycopg.Connection,
    project_id: UUID,
    slug: str,
    *,
    top_claims: int = DEFAULT_TOP_CLAIMS,
) -> NodeCard:
    """The progressive-disclosure unit for one node.

    Title and description are derived (the schema stores neither); see
    :func:`derive_title` / :func:`derive_description`.  ``updated_at`` is the
    node's ``created_at``: ``node_versions`` rows carry no timestamp, so no
    finer-grained update time exists to report.
    """

    if top_claims < 0:
        raise InvalidRequestError("top_claims must not be negative")
    _require_project(conn, project_id)
    row = _node_row(conn, project_id, slug)
    node_id = UUID(str(_val(row, "id", 0)))
    node_type = str(_val(row, "node_type", 2))
    status = str(_val(row, "status", 3))

    claim_rows, claim_total = _attached_claims(conn, project_id, node_id, limit=max(top_claims, 1))
    if top_claims == 0:
        claim_rows = []
    texts = [str(_val(claim, "text", 1)) for claim in claim_rows]
    title = derive_title(slug)
    source_rows = _source_rows(conn, project_id, node_id)
    version = _val(row, "version", 5)
    return NodeCard(
        project_id=project_id,
        slug=slug,
        node_type=node_type,
        status=status,
        title=title,
        description=derive_description(texts, fallback=title),
        claim_count=claim_total,
        top_claims=tuple(
            TopClaim(
                claim_id=UUID(str(_val(claim, "id", 0))),
                ref=claim_ref(UUID(str(_val(claim, "id", 0)))),
                text=_clip(str(_val(claim, "text", 1)), SNIPPET_MAX_CHARS),
            )
            for claim in claim_rows
        ),
        source_documents=tuple(
            SourceDocumentRef(
                slug=document_slug(str(_val(source, "source_uri", 0))),
                sha256_prefix=str(_val(source, "sha256", 1))[:SHA256_PREFIX_CHARS],
            )
            for source in source_rows
        ),
        trust=trust_tier(
            status=status,
            source_count=len(source_rows),
            contradiction_count=_contradiction_count(conn, project_id, node_id),
        ),
        current_version=None if version is None else int(version),
        updated_at=_val(row, "created_at", 4),
    )


def _edge_rows(
    conn: psycopg.Connection,
    project_id: UUID,
    node_id: UUID,
    *,
    limit: int | None,
    offset: int = 0,
) -> tuple[list[dict | tuple], int]:
    total_row = conn.execute(
        "SELECT count(*) AS n FROM edges WHERE project_id = %s AND (src_node = %s OR dst_node = %s)",
        (project_id, node_id, node_id),
    ).fetchone()
    total = int(_val(total_row, "n", 0)) if total_row is not None else 0
    rows = conn.execute(
        f"""
        SELECT e.id, e.edge_type,
               CASE WHEN e.src_node = %s THEN 'out' ELSE 'in' END AS direction,
               CASE WHEN e.src_node = %s THEN dst.slug ELSE src.slug END AS other_slug
        FROM edges e
        JOIN nodes src ON src.id = e.src_node AND src.project_id = e.project_id
        JOIN nodes dst ON dst.id = e.dst_node AND dst.project_id = e.project_id
        WHERE e.project_id = %s AND (e.src_node = %s OR e.dst_node = %s)
        ORDER BY e.edge_type, direction, other_slug, e.id
        {_page_clause(limit)}
        """,
        (node_id, node_id, project_id, node_id, node_id, *_page_params(limit, offset)),
    ).fetchall()
    return list(rows), total


def _edge_provenance(
    conn: psycopg.Connection, project_id: UUID, edge_ids: Sequence[UUID]
) -> dict[UUID, tuple[tuple[UUID, ...], tuple[str, ...]]]:
    """Claim ids and document slugs per edge, in one batched query (no N+1)."""

    if not edge_ids:
        return {}
    rows = conn.execute(
        """
        SELECT es.edge_id, es.claim_id, d.source_uri
        FROM edge_sources es
        JOIN claims c ON c.id = es.claim_id AND c.project_id = es.project_id
        JOIN documents d ON d.id = c.document_id AND d.project_id = c.project_id
        WHERE es.project_id = %s AND es.edge_id = ANY(%s)
        ORDER BY es.edge_id, es.claim_id
        """,
        (project_id, list(edge_ids)),
    ).fetchall()
    claims: dict[UUID, list[UUID]] = {}
    slugs: dict[UUID, set[str]] = {}
    for row in rows:
        edge_id = UUID(str(_val(row, "edge_id", 0)))
        claims.setdefault(edge_id, []).append(UUID(str(_val(row, "claim_id", 1))))
        slugs.setdefault(edge_id, set()).add(document_slug(str(_val(row, "source_uri", 2))))
    return {edge_id: (tuple(claims[edge_id]), tuple(sorted(slugs[edge_id]))) for edge_id in claims}


def node_page(
    conn: psycopg.Connection,
    project_id: UUID,
    slug: str,
    *,
    include_claims: bool = True,
    include_edges: bool = True,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> NodePage:
    """The full read of one node, with claims and edges paginated.

    Claims keep the canonical ``(ledger position, claim id)`` order and edges
    are ordered ``(edge_type, direction, other slug, edge id)``, so a page
    boundary never depends on insertion order or physical row order.  Edge
    provenance is fetched in one batched query for the whole page.
    """

    _check_page(limit, offset)
    _require_project(conn, project_id)
    row = _node_row(conn, project_id, slug)
    node_id = UUID(str(_val(row, "id", 0)))
    version = _val(row, "version", 5)
    rendered = _val(row, "rendered_text", 6)

    claims_page: Page[PageClaim] | None = None
    if include_claims:
        claim_rows, claim_total = _attached_claims(
            conn, project_id, node_id, limit=limit, offset=offset
        )
        claims_page = Page(
            items=tuple(
                PageClaim(
                    claim_id=UUID(str(_val(claim, "id", 0))),
                    ref=claim_ref(UUID(str(_val(claim, "id", 0)))),
                    text=str(_val(claim, "text", 1)),
                    document_slug=document_slug(str(_val(claim, "source_uri", 2))),
                    position=(
                        None
                        if _val(claim, "position", 3) is None
                        else int(_val(claim, "position", 3))
                    ),
                    block_type=(
                        None
                        if _val(claim, "block_type", 4) is None
                        else str(_val(claim, "block_type", 4))
                    ),
                )
                for claim in claim_rows
            ),
            total=claim_total,
            limit=limit,
            offset=offset,
            has_more=offset + len(claim_rows) < claim_total,
        )

    edges_page: Page[EdgeRecord] | None = None
    if include_edges:
        edge_rows, edge_total = _edge_rows(conn, project_id, node_id, limit=limit, offset=offset)
        edge_ids = [UUID(str(_val(edge, "id", 0))) for edge in edge_rows]
        provenance = _edge_provenance(conn, project_id, edge_ids)
        edges_page = Page(
            items=tuple(
                EdgeRecord(
                    edge_id=edge_id,
                    edge_type=str(_val(edge, "edge_type", 1)),
                    direction=str(_val(edge, "direction", 2)),
                    other_slug=str(_val(edge, "other_slug", 3)),
                    source_claim_ids=provenance.get(edge_id, ((), ()))[0],
                    source_documents=provenance.get(edge_id, ((), ()))[1],
                )
                for edge, edge_id in zip(edge_rows, edge_ids, strict=True)
            ),
            total=edge_total,
            limit=limit,
            offset=offset,
            has_more=offset + len(edge_rows) < edge_total,
        )

    return NodePage(
        project_id=project_id,
        slug=slug,
        node_type=str(_val(row, "node_type", 2)),
        status=str(_val(row, "status", 3)),
        current_version=None if version is None else int(version),
        rendered_text=None if rendered is None else str(rendered),
        claims=claims_page,
        edges=edges_page,
    )


def claim_detail(conn: psycopg.Connection, project_id: UUID, claim_id: UUID | str) -> ClaimDetail:
    """One claim with its passage, document, channel, and trust signals.

    ``claim_id`` must be the canonical full UUID (Ruling 22: short refs are
    prose-only).  A claim from another project is indistinguishable from a
    missing one.  ``anchor_span`` is returned as the stored JSONB mapping
    (the compile contract writes ``{basis, start, end}``).
    """

    _require_project(conn, project_id)
    try:
        canonical = claim_id if isinstance(claim_id, UUID) else UUID(str(claim_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise InvalidRequestError(f"invalid claim id: {claim_id!r}") from exc
    row = conn.execute(
        """
        SELECT c.id, c.text, c.anchor_quote, c.anchor_span,
               d.id AS document_id, d.source_uri,
               ch.id AS channel_id, ch.kind AS channel_kind, ch.ordinal AS channel_ordinal,
               n.id AS citation_node_id, n.slug AS citation_node_slug, n.status AS node_status
        FROM claims c
        JOIN documents d ON d.id = c.document_id AND d.project_id = c.project_id
        JOIN channels ch
          ON ch.id = c.channel_id AND ch.document_id = c.document_id
         AND ch.project_id = c.project_id
        JOIN nodes n ON n.id = c.citation_node_id AND n.project_id = c.project_id
        WHERE c.project_id = %s AND c.id = %s
        """,
        (project_id, canonical),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"claim {canonical} not found in project {project_id}")
    citation_node_id = UUID(str(_val(row, "citation_node_id", 9)))
    metrics = conn.execute(
        """
        SELECT
          (SELECT count(*) FROM node_sources ns
            WHERE ns.project_id = %s AND ns.node_id = %s) AS source_count,
          (SELECT count(*) FROM edges e
            WHERE e.project_id = %s AND e.edge_type = 'contradicts'
              AND (e.src_node = %s OR e.dst_node = %s)) AS contradiction_count
        """,
        (project_id, citation_node_id, project_id, citation_node_id, citation_node_id),
    ).fetchone()
    source_count = int(_val(metrics, "source_count", 0)) if metrics is not None else 0
    contradictions = int(_val(metrics, "contradiction_count", 1)) if metrics is not None else 0
    node_status = str(_val(row, "node_status", 11))
    return ClaimDetail(
        project_id=project_id,
        claim_id=canonical,
        ref=claim_ref(canonical),
        text=str(_val(row, "text", 1)),
        anchor_quote=str(_val(row, "anchor_quote", 2)),
        anchor_span=dict(_val(row, "anchor_span", 3) or {}),
        document_id=UUID(str(_val(row, "document_id", 4))),
        document_slug=document_slug(str(_val(row, "source_uri", 5))),
        source_uri=str(_val(row, "source_uri", 5)),
        channel_id=str(_val(row, "channel_id", 6)),
        channel_kind=str(_val(row, "channel_kind", 7)),
        channel_ordinal=int(_val(row, "channel_ordinal", 8)),
        citation_node_slug=str(_val(row, "citation_node_slug", 10)),
        node_status=node_status,
        trust=trust_tier(
            status=node_status,
            source_count=source_count,
            contradiction_count=contradictions,
        ),
    )


def list_nodes(
    conn: psycopg.Connection,
    project_id: UUID,
    *,
    node_type: str | None = None,
    status: str | None = None,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> Page[NodeSummary]:
    """Cheap node listing, filtered and paginated in a stable order.

    Order is ``(slug, id)``; the slug is unique per project, so ties are
    impossible and pages are stable even if rows are inserted between reads
    (a new row can only shift rows after its own slug).
    """

    _check_page(limit, offset)
    _require_project(conn, project_id)
    if node_type is not None and node_type not in NODE_TYPES:
        raise InvalidRequestError(
            f"unknown node type {node_type!r}; expected one of {', '.join(NODE_TYPES)}"
        )
    if status is not None and status not in NODE_STATUSES:
        raise InvalidRequestError(
            f"unknown node status {status!r}; expected one of {', '.join(NODE_STATUSES)}"
        )
    filters = ""
    params: list[object] = [project_id]
    if node_type is not None:
        filters += " AND n.node_type = %s"
        params.append(node_type)
    if status is not None:
        filters += " AND n.status = %s"
        params.append(status)
    total_row = conn.execute(
        f"SELECT count(*) AS n FROM nodes n WHERE n.project_id = %s{filters}", tuple(params)
    ).fetchone()
    total = int(_val(total_row, "n", 0)) if total_row is not None else 0
    rows = conn.execute(
        f"""
        SELECT n.id, n.slug, n.node_type, n.status, nv.version, n.created_at
        FROM nodes n
        LEFT JOIN node_versions nv
          ON nv.id = n.current_version_id AND nv.project_id = n.project_id
        WHERE n.project_id = %s{filters}
        ORDER BY n.slug, n.id
        LIMIT %s OFFSET %s
        """,
        (*params, limit, offset),
    ).fetchall()
    items = tuple(
        NodeSummary(
            node_id=UUID(str(_val(row, "id", 0))),
            slug=str(_val(row, "slug", 1)),
            node_type=str(_val(row, "node_type", 2)),
            status=str(_val(row, "status", 3)),
            current_version=None
            if _val(row, "version", 4) is None
            else int(_val(row, "version", 4)),
            created_at=_val(row, "created_at", 5),
        )
        for row in rows
    )
    return Page(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(items) < total,
    )
