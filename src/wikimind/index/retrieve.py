"""Retrieval substrates over the schema: ANN, k-hop expansion, full-text, hybrid.

Thin, library-only building blocks for the later QA lane. Each substrate
returns its own deterministic order, and :func:`rrf_fuse` is available as an
explicit fusion step; :func:`hybrid_fetch` keeps first-seen union as its
default fusion policy. Every query scopes by ``project_id`` per schema.md,
every version-bearing path additionally scopes to a node's CURRENT version
(superseded versions never surface), and every list is returned in a
deterministic order.

Hits carry the node's ``status`` and, by default, ``archived``/``retracted``
nodes are excluded from results (``exclude_statuses``); passing an empty
sequence restores the unfiltered behavior. This filter is a deliberate default
change from the unfiltered substrates of earlier lanes: tombstoned nodes no
longer consume retrieval slots, though graph traversal still bridges through
them. :func:`k_hop_expansion` also takes optional ``max_rows`` /
``max_degree`` caps, both unbounded by default.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

import psycopg

from ..prices import EMBED_MODEL
from .store import format_vector, validate_query_vector

# Frozen schema status domain (nodes.status CHECK).
NODE_STATUSES = ("active", "stale", "superseded", "archived", "retracted")
# Tombstoned/retracted nodes never consume retrieval slots by default.
DEFAULT_EXCLUDED_STATUSES = ("archived", "retracted")
# Reciprocal rank fusion constant: k damps the weight of top ranks.
DEFAULT_RRF_K = 60

FusionMode = Literal["union", "rrf"]


class _NodeIdHit(Protocol):
    """Anything a fusion stream can rank: an object carrying ``node_id``."""

    node_id: UUID


def _hit_node_id(hit: UUID | _NodeIdHit) -> UUID:
    return hit if isinstance(hit, UUID) else hit.node_id


def _hit_status(hit: object) -> str | None:
    status = getattr(hit, "status", None)
    return str(status) if status is not None else None


def _validate_status_filter(exclude_statuses: Sequence[str]) -> list[str]:
    """Return the status filter as a list, rejecting names outside the domain."""

    if isinstance(exclude_statuses, str):
        raise TypeError("exclude_statuses must be a sequence of status names, not a string")
    unknown = sorted(set(exclude_statuses) - set(NODE_STATUSES))
    if unknown:
        raise ValueError(f"unknown node statuses: {', '.join(unknown)}")
    return list(exclude_statuses)


def _val(row: object, key: str, index: int) -> object:
    """Read a column under either psycopg row factory.

    The QA path connects with ``dict_row``; the index path and the DB tests
    use the default positional factory.  Retrieval is a shared substrate, so
    it accepts both rather than forcing callers to pick a factory.  This keeps
    the QA command's ``dict_row`` convention consistent end to end (Ruling 23).
    """

    return row[key] if isinstance(row, dict) else row[index]  # type: ignore[index]


@dataclass(frozen=True, slots=True)
class AnnHit:
    """One vector-ANN result; ``similarity`` is cosine similarity in [-1, 1]."""

    node_id: UUID
    node_version_id: UUID
    similarity: float
    status: str = "active"


@dataclass(frozen=True, slots=True)
class FtsHit:
    """One full-text result over node version prose."""

    node_id: UUID
    node_version_id: UUID
    version: int
    rank: float
    status: str = "active"


@dataclass(frozen=True, slots=True)
class GraphHit:
    """One node reached by graph expansion; ``depth`` is the minimum hop count."""

    node_id: UUID
    depth: int
    slug: str
    node_type: str
    status: str


@dataclass(frozen=True, slots=True)
class RankedHit:
    """One fused hit: RRF score, per-stream ranks, and the node's status."""

    node_id: UUID
    score: float
    per_stream_ranks: Mapping[str, int]
    status: str | None = None


@dataclass(frozen=True, slots=True)
class HybridHits:
    """The three substrate result lists plus the combined node order.

    ``node_ids`` keeps first-seen order across ``ann``, then ``fts``, then
    ``graph`` under the default union policy. With ``fusion="rrf"`` it is the
    fused order instead and ``ranked`` carries the scores and per-stream
    ranks; union mode leaves ``ranked`` empty.
    """

    ann: list[AnnHit]
    fts: list[FtsHit]
    graph: list[GraphHit]
    node_ids: list[UUID]
    ranked: tuple[RankedHit, ...] = ()


def rrf_fuse(
    streams: Mapping[str, Sequence[UUID | _NodeIdHit]],
    *,
    k: int = DEFAULT_RRF_K,
    weights: Mapping[str, float] | None = None,
) -> list[RankedHit]:
    """Fuse ordered hit streams with reciprocal rank fusion (RRF).

    ``streams`` maps a stream name to its hits, best first; a hit is any
    object with a ``node_id`` attribute, or a bare node id. A node's fused
    score is ``sum(weight_s / (k + rank_s))`` over the streams that returned
    it, with 1-based ranks over distinct hits and an omitted weight meaning
    ``1.0``. A node repeated inside one stream keeps only its first (best)
    rank. Streams with weight ``0`` are skipped entirely.

    Ordering is deterministic: fused score descending, then best single rank
    ascending, then node id. Scores are summed with :func:`math.fsum`, so
    mathematically equal totals compare equal regardless of stream order and
    the documented tie-break actually applies. ``k`` damps the influence of
    top ranks (the classic default is 60). ``weights`` may only name streams
    that exist and every weight must be finite and non-negative.
    """

    if k < 1:
        raise ValueError("k must be positive")
    resolved_weights = dict(weights or {})
    unknown = sorted(set(resolved_weights) - set(streams))
    if unknown:
        raise ValueError(f"weights name unknown streams: {', '.join(unknown)}")
    for name, weight in resolved_weights.items():
        try:
            value = float(weight)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"weight for stream {name!r} must be a number") from exc
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"weight for stream {name!r} must be finite and non-negative")

    terms: dict[UUID, list[float]] = {}
    per_stream: dict[UUID, dict[str, int]] = {}
    best_rank: dict[UUID, int] = {}
    statuses: dict[UUID, str] = {}
    for name, hits in streams.items():
        weight = float(resolved_weights.get(name, 1.0))
        if weight == 0:
            continue
        seen: set[UUID] = set()
        rank = 0
        for hit in hits:
            node_id = _hit_node_id(hit)
            if node_id in seen:
                continue
            seen.add(node_id)
            rank += 1
            terms.setdefault(node_id, []).append(weight / (k + rank))
            per_stream.setdefault(node_id, {})[name] = rank
            best_rank[node_id] = min(best_rank.get(node_id, rank), rank)
            status = _hit_status(hit)
            if status is not None:
                statuses.setdefault(node_id, status)

    # fsum is exactly rounded, so equal mathematical totals are bit-equal
    # regardless of the order streams contributed their terms.
    scores = {node_id: math.fsum(node_terms) for node_id, node_terms in terms.items()}
    ordered = sorted(scores, key=lambda node_id: (-scores[node_id], best_rank[node_id], node_id))
    return [
        RankedHit(
            node_id=node_id,
            score=scores[node_id],
            per_stream_ranks=per_stream[node_id],
            status=statuses.get(node_id),
        )
        for node_id in ordered
    ]


def ann_search(
    conn: psycopg.Connection,
    project_id: UUID,
    query_vector: Sequence[float],
    *,
    k: int = 10,
    model: str = EMBED_MODEL,
    exclude_node_types: Sequence[str] = (),
    exclude_statuses: Sequence[str] = DEFAULT_EXCLUDED_STATUSES,
) -> list[AnnHit]:
    """Top-k node versions by cosine similarity, served by the HNSW index.

    Only embeddings produced by ``model`` are searched, and only those on a
    node's CURRENT version: superseded versions never surface, even if an
    embedding row for them still exists. Ordered by similarity descending,
    ties broken by node version id.

    ``exclude_node_types`` is applied in SQL *before* the LIMIT, so a caller
    that bars citation nodes cannot have its whole result page swallowed by
    them. An empty sequence is a no-op (``<> ALL('{}')`` is vacuously true).
    Graph expansion is a separate function and is deliberately unaffected:
    excluded node types remain traversable.

    ``exclude_statuses`` likewise filters before the LIMIT and defaults to
    ``archived``/``retracted`` so tombstoned nodes cannot consume result
    slots; pass ``()`` to keep every status. The joined version and node are
    pinned to ``project_id`` as well, so a malformed cross-project embedding
    row cannot leak a foreign node.

    ``query_vector`` must have :data:`~wikimind.prices.EMBED_DIM` finite
    components; a bad vector is rejected with ``ValueError`` before it reaches
    Postgres.

    Planner caveat: the current-version, type, and status filters are applied
    at scan time, after HNSW has selected its candidates. On pgvector
    deployments without iterative index scans, a corpus dominated by
    superseded, excluded-type, or tombstoned rows can therefore return fewer
    than ``k`` hits - even zero - although eligible embeddings exist.
    Correctness is unaffected; completeness at scale is the caveat.
    """

    if k < 1:
        raise ValueError("k must be positive")
    statuses = _validate_status_filter(exclude_statuses)
    validate_query_vector(query_vector)
    literal = format_vector(list(query_vector))
    rows = conn.execute(
        """
        SELECT nv.node_id, e.node_version_id, n.status,
               1 - (e.vec <=> %s::vector) AS similarity
        FROM embeddings e
        JOIN node_versions nv ON nv.id = e.node_version_id AND nv.project_id = e.project_id
        JOIN nodes n ON n.id = nv.node_id AND n.project_id = nv.project_id
        WHERE e.project_id = %s AND e.model = %s
          AND n.current_version_id = nv.id
          AND n.node_type <> ALL(%s::text[])
          AND n.status <> ALL(%s::text[])
        ORDER BY e.vec <=> %s::vector, e.node_version_id
        LIMIT %s
        """,
        (literal, project_id, model, list(exclude_node_types), statuses, literal, k),
    ).fetchall()
    return [
        AnnHit(
            node_id=_val(row, "node_id", 0),
            node_version_id=_val(row, "node_version_id", 1),
            status=str(_val(row, "status", 2)),
            similarity=float(_val(row, "similarity", 3)),
        )
        for row in rows
    ]


def k_hop_expansion(
    conn: psycopg.Connection,
    project_id: UUID,
    node_ids: Sequence[UUID],
    *,
    hops: int = 1,
    max_rows: int | None = None,
    max_degree: int | None = None,
    exclude_statuses: Sequence[str] = DEFAULT_EXCLUDED_STATUSES,
) -> list[GraphHit]:
    """Nodes within ``hops`` edges of the seeds, following edges in both directions.

    Depth is the minimum hop count from any seed; seeds come back at depth 0.
    Seeds outside ``project_id`` are dropped, and the traversal only follows
    edges of the same project, so cross-project references cannot leak.
    Ordered by (depth, node id).

    ``exclude_statuses`` filters the *returned* nodes (default
    ``archived``/``retracted``; ``()`` disables). Traversal is unaffected: an
    excluded node can still bridge two included ones. ``max_rows`` caps the
    returned list after ordering (shallowest first) and ``max_degree`` caps
    how many distinct neighbours each node may fan out through per hop,
    keeping the lowest neighbour ids. Both default to ``None`` (unbounded),
    which preserves the original traversal exactly. The degree guard counts
    every incident edge, including edges back to already-visited nodes, so it
    is a safety valve rather than a guarantee that every reachable node is
    returned.
    """

    if hops < 0:
        raise ValueError("hops must not be negative")
    if max_rows is not None and max_rows < 1:
        raise ValueError("max_rows must be positive")
    if max_degree is not None and max_degree < 1:
        raise ValueError("max_degree must be positive")
    statuses = _validate_status_filter(exclude_statuses)
    seeds = sorted(set(node_ids))
    if not seeds:
        return []

    if max_degree is not None:
        recursive = """
            SELECT neighbour.node_id, w.depth + 1
            FROM walk w
            JOIN LATERAL (
                SELECT DISTINCT
                       CASE WHEN e.src_node = w.node_id THEN e.dst_node ELSE e.src_node END
                       AS node_id
                FROM edges e
                WHERE e.project_id = %s
                  AND (e.src_node = w.node_id OR e.dst_node = w.node_id)
                ORDER BY 1
                LIMIT %s
            ) neighbour ON TRUE
            WHERE w.depth < %s"""
        recursive_params: tuple[object, ...] = (project_id, max_degree, hops)
    else:
        recursive = """
            SELECT CASE WHEN e.src_node = w.node_id THEN e.dst_node ELSE e.src_node END,
                   w.depth + 1
            FROM walk w
            JOIN edges e ON e.project_id = %s
                AND (e.src_node = w.node_id OR e.dst_node = w.node_id)
            WHERE w.depth < %s"""
        recursive_params = (project_id, hops)

    # The cap clauses are only emitted when asked for, so the default query is
    # byte-for-byte the unbounded traversal and keeps its plan.
    row_limit = "LIMIT %s" if max_rows is not None else ""
    params: list[object] = [project_id, seeds, *recursive_params, project_id, statuses]
    if max_rows is not None:
        params.append(max_rows)
    rows = conn.execute(
        f"""
        WITH RECURSIVE walk(node_id, depth) AS (
            SELECT n.id, 0
            FROM nodes n
            WHERE n.project_id = %s AND n.id = ANY(%s)
            UNION
            {recursive}
        )
        SELECT n.id, MIN(w.depth) AS depth, n.slug, n.node_type, n.status
        FROM walk w
        JOIN nodes n ON n.id = w.node_id AND n.project_id = %s
        WHERE n.status <> ALL(%s::text[])
        GROUP BY n.id, n.slug, n.node_type, n.status
        ORDER BY 2, n.id
        {row_limit}
        """,
        params,
    ).fetchall()
    return [
        GraphHit(
            node_id=_val(row, "id", 0),
            depth=int(_val(row, "depth", 1)),
            slug=_val(row, "slug", 2),
            node_type=_val(row, "node_type", 3),
            status=_val(row, "status", 4),
        )
        for row in rows
    ]


def fulltext_search(
    conn: psycopg.Connection,
    project_id: UUID,
    query: str,
    *,
    k: int = 10,
    exclude_node_types: Sequence[str] = (),
    exclude_statuses: Sequence[str] = DEFAULT_EXCLUDED_STATUSES,
) -> list[FtsHit]:
    """Match node version prose with ``websearch_to_tsquery`` over the stored tsvector.

    ``query`` uses Postgres websearch syntax (plain words, ``OR``, quoted
    phrases); it never raises on odd input, it just matches nothing.  Only a
    node's CURRENT version is searched: superseded versions never surface.
    Ordered by ``ts_rank`` descending, ties broken by node version id.

    ``exclude_node_types`` is applied in SQL before the LIMIT (empty = no-op),
    exactly as in :func:`ann_search`. ``exclude_statuses`` defaults to
    ``archived``/``retracted`` and is likewise applied before the LIMIT.
    """

    if k < 1:
        raise ValueError("k must be positive")
    statuses = _validate_status_filter(exclude_statuses)
    rows = conn.execute(
        """
        SELECT nv.node_id, nv.id, nv.version, n.status,
               ts_rank(nv.fts, websearch_to_tsquery('english', %s)) AS score
        FROM node_versions nv
        JOIN nodes n ON n.id = nv.node_id AND n.project_id = nv.project_id
        WHERE nv.project_id = %s
          AND n.current_version_id = nv.id
          AND n.node_type <> ALL(%s::text[])
          AND n.status <> ALL(%s::text[])
          AND nv.fts @@ websearch_to_tsquery('english', %s)
        ORDER BY score DESC, nv.id
        LIMIT %s
        """,
        (query, project_id, list(exclude_node_types), statuses, query, k),
    ).fetchall()
    return [
        FtsHit(
            node_id=_val(row, "node_id", 0),
            node_version_id=_val(row, "id", 1),
            version=int(_val(row, "version", 2)),
            status=str(_val(row, "status", 3)),
            rank=float(_val(row, "score", 4)),
        )
        for row in rows
    ]


def hybrid_fetch(
    conn: psycopg.Connection,
    project_id: UUID,
    *,
    query_vector: Sequence[float] | None = None,
    query_text: str | None = None,
    seed_node_ids: Sequence[UUID] = (),
    k: int = 10,
    hops: int = 1,
    model: str = EMBED_MODEL,
    exclude_node_types: Sequence[str] = (),
    exclude_statuses: Sequence[str] = DEFAULT_EXCLUDED_STATUSES,
    fusion: FusionMode = "union",
    rrf_k: int = DEFAULT_RRF_K,
    rrf_weights: Mapping[str, float] | None = None,
    max_rows: int | None = None,
    max_degree: int | None = None,
) -> HybridHits:
    """Run the retrieval substrates and combine their results by node id.

    ANN runs when ``query_vector`` is given, full-text when ``query_text`` is
    given, and k-hop expansion always runs, seeded with ``seed_node_ids``
    plus whatever the first two returned.

    ``fusion`` selects the combination policy. ``"union"`` (the default)
    keeps first-seen order across ``ann``, ``fts``, then ``graph`` with no
    cross-source ranking. ``"rrf"`` fuses the three streams with
    :func:`rrf_fuse` (``rrf_k``, optional ``rrf_weights`` keyed by stream
    name) and exposes the result in ``HybridHits.ranked``; ``node_ids`` is
    then the fused order. A node found by several streams accumulates
    contributions from each. ``rrf_k``/``rrf_weights`` apply only to the RRF
    path and are ignored under union.

    ``exclude_node_types`` filters the ANN/FTS seed searches only (before
    their LIMIT); k-hop traversal is unaffected. ``exclude_statuses`` applies
    to all three substrates (default ``archived``/``retracted``).
    ``max_rows``/``max_degree`` bound the graph expansion; both unbounded by
    default.
    """

    if fusion not in ("union", "rrf"):
        raise ValueError("fusion must be 'union' or 'rrf'")
    if query_vector is None and query_text is None and not seed_node_ids:
        raise ValueError("hybrid_fetch needs a query_vector, query_text, or seed_node_ids")

    ann_hits = (
        ann_search(
            conn,
            project_id,
            query_vector,
            k=k,
            model=model,
            exclude_node_types=exclude_node_types,
            exclude_statuses=exclude_statuses,
        )
        if query_vector is not None
        else []
    )
    fts_hits = (
        fulltext_search(
            conn,
            project_id,
            query_text,
            k=k,
            exclude_node_types=exclude_node_types,
            exclude_statuses=exclude_statuses,
        )
        if query_text is not None
        else []
    )

    seeds: set[UUID] = set(seed_node_ids)
    seeds.update(hit.node_id for hit in ann_hits)
    seeds.update(hit.node_id for hit in fts_hits)
    graph_hits = (
        k_hop_expansion(
            conn,
            project_id,
            seeds,
            hops=hops,
            max_rows=max_rows,
            max_degree=max_degree,
            exclude_statuses=exclude_statuses,
        )
        if seeds
        else []
    )

    if fusion == "rrf":
        ranked = rrf_fuse(
            {"ann": ann_hits, "fts": fts_hits, "graph": graph_hits},
            k=rrf_k,
            weights=rrf_weights,
        )
        return HybridHits(
            ann=ann_hits,
            fts=fts_hits,
            graph=graph_hits,
            node_ids=[hit.node_id for hit in ranked],
            ranked=tuple(ranked),
        )

    union: dict[UUID, None] = {}
    for hit in (*ann_hits, *fts_hits, *graph_hits):
        union.setdefault(hit.node_id, None)

    return HybridHits(
        ann=ann_hits,
        fts=fts_hits,
        graph=graph_hits,
        node_ids=list(union),
    )
