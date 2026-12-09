"""Retrieval fusion policy: RRF math, status-aware hits, caps, validation."""

from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID, uuid4

import psycopg
import pytest
from index_seed import (
    basis_vector,
    seed_edge,
    seed_embedding,
    seed_node,
    seed_node_version,
    seed_project,
)

from wikimind.index import (
    AnnHit,
    GraphHit,
    RankedHit,
    ann_search,
    fulltext_search,
    hybrid_fetch,
    k_hop_expansion,
    rrf_fuse,
)

MODEL = "test-fusion-model"


@pytest.fixture
def index_conn(test_dsn: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(test_dsn, autocommit=True) as conn:
        yield conn


def _node(n: int) -> UUID:
    """Deterministic UUID for hand-computed expectations."""

    return UUID(int=n)


# --- RRF math ---------------------------------------------------------------


def test_rrf_fuse_known_answer_scores_and_order() -> None:
    n1, n2, n3 = _node(1), _node(2), _node(3)
    fused = rrf_fuse({"a": [n1, n2, n3], "b": [n2, n1]}, k=60)

    # n1: 1/(60+1) + 1/(60+2); n2: 1/(60+2) + 1/(60+1); n3: 1/(60+3).
    assert [hit.node_id for hit in fused] == [n1, n2, n3]
    assert fused[0].score == pytest.approx(1 / 61 + 1 / 62)
    assert fused[1].score == pytest.approx(1 / 62 + 1 / 61)
    assert fused[2].score == pytest.approx(1 / 63)
    assert fused[0].per_stream_ranks == {"a": 1, "b": 2}
    assert fused[1].per_stream_ranks == {"a": 2, "b": 1}
    assert fused[2].per_stream_ranks == {"a": 3}


def test_rrf_fuse_weights_scale_stream_contributions() -> None:
    n1, n2 = _node(1), _node(2)
    fused = rrf_fuse({"a": [n1, n2], "b": [n2]}, k=60, weights={"a": 2.0})

    assert [hit.node_id for hit in fused] == [n2, n1]
    assert fused[0].score == pytest.approx(2 / 62 + 1 / 61)
    assert fused[1].score == pytest.approx(2 / 61)

    # A zero weight disables the stream instead of emitting score-0 hits.
    disabled = rrf_fuse({"a": [n1], "b": [n2]}, weights={"b": 0.0})
    assert [hit.node_id for hit in disabled] == [n1]


def test_rrf_fuse_sums_independently_of_stream_order() -> None:
    """fsum: equal mathematical totals are bit-equal, so the tie-break applies."""

    n1, n2 = _node(1), _node(2)
    fillers = [_node(100 + index) for index in range(10)]
    streams = {
        "a": [n1, n2],
        "b": [n2, *fillers[:5], n1],
        "c": [fillers[5], n1, *fillers[6:10], n2],
    }

    fused = rrf_fuse(streams)

    assert fused[0].per_stream_ranks == {"a": 1, "b": 7, "c": 2}
    assert fused[1].per_stream_ranks == {"a": 2, "b": 1, "c": 7}
    assert fused[0].score == fused[1].score
    assert [hit.node_id for hit in fused[:2]] == [n1, n2]


def test_rrf_fuse_ties_break_by_best_rank_then_node_id() -> None:
    n1, n2, n3 = _node(1), _node(2), _node(3)

    # n1 and n2 tie on score and best rank (1); the node id decides.
    fused = rrf_fuse({"a": [n1, n2], "b": [n2, n1]})
    assert [hit.node_id for hit in fused[:2]] == [n1, n2]
    assert fused[0].score == fused[1].score

    # Reversing stream insertion order and hit order changes nothing.
    again = rrf_fuse({"b": [n1, n2], "a": [n2, n1]})
    assert [hit.node_id for hit in again[:2]] == [n1, n2]

    # A duplicate inside one stream keeps only its best (first) rank, and
    # does not consume a rank position from the next distinct hit.
    fused = rrf_fuse({"a": [n3, n3, n1]})
    assert fused[0].per_stream_ranks == {"a": 1}
    assert fused[0].node_id == n3
    assert fused[1].per_stream_ranks == {"a": 2}


def test_rrf_fuse_rejects_bad_parameters() -> None:
    assert rrf_fuse({}) == []
    with pytest.raises(ValueError, match="k must be positive"):
        rrf_fuse({"a": [_node(1)]}, k=0)
    with pytest.raises(ValueError, match="unknown streams"):
        rrf_fuse({"a": [_node(1)]}, weights={"nope": 1.0})
    with pytest.raises(ValueError, match="non-negative"):
        rrf_fuse({"a": [_node(1)]}, weights={"a": -1.0})
    with pytest.raises(ValueError, match="non-negative"):
        rrf_fuse({"a": [_node(1)]}, weights={"a": float("nan")})


def test_rrf_fuse_carries_status_from_hits() -> None:
    node = _node(1)
    ann = AnnHit(node_id=node, node_version_id=_node(2), similarity=0.5, status="stale")

    fused = rrf_fuse({"ann": [ann]})

    assert fused == [
        RankedHit(node_id=node, score=1 / 61, per_stream_ranks={"ann": 1}, status="stale")
    ]


# --- Status-aware hits ------------------------------------------------------


def test_status_filter_excludes_archived_by_default(index_conn) -> None:
    project_id = seed_project(index_conn, uuid4().hex)
    active = seed_node(index_conn, project_id, "active-page")
    archived = seed_node(index_conn, project_id, "archived-page", status="archived")
    retracted = seed_node(index_conn, project_id, "retracted-page", status="retracted")
    for node_id, text in (
        (active, "ferret active page"),
        (archived, "ferret archived page"),
        (retracted, "ferret retracted page"),
    ):
        version = seed_node_version(index_conn, project_id, node_id, text)
        seed_embedding(index_conn, project_id, version, MODEL, basis_vector(0))

    ann = ann_search(index_conn, project_id, basis_vector(0), k=10, model=MODEL)
    assert [hit.node_id for hit in ann] == [active]
    assert ann[0].status == "active"

    fts = fulltext_search(index_conn, project_id, "ferret")
    assert [hit.node_id for hit in fts] == [active]
    assert fts[0].status == "active"

    # Opting out of the filter returns everything, status carried on each hit.
    all_ann = ann_search(
        index_conn, project_id, basis_vector(0), k=10, model=MODEL, exclude_statuses=()
    )
    assert {hit.node_id for hit in all_ann} == {active, archived, retracted}
    assert {hit.node_id: hit.status for hit in all_ann} == {
        active: "active",
        archived: "archived",
        retracted: "retracted",
    }
    all_fts = fulltext_search(index_conn, project_id, "ferret", exclude_statuses=())
    assert {hit.node_id for hit in all_fts} == {active, archived, retracted}

    # The filter propagates through hybrid_fetch to every substrate.
    hybrid = hybrid_fetch(index_conn, project_id, query_vector=basis_vector(0), model=MODEL)
    assert {hit.node_id for hit in hybrid.graph} == {active}
    hybrid_all = hybrid_fetch(
        index_conn, project_id, query_vector=basis_vector(0), model=MODEL, exclude_statuses=()
    )
    assert {hit.node_id for hit in hybrid_all.graph} == {active, archived, retracted}

    with pytest.raises(ValueError, match="unknown node statuses"):
        ann_search(
            index_conn, project_id, basis_vector(0), model=MODEL, exclude_statuses=("bogus",)
        )
    with pytest.raises(TypeError, match="not a string"):
        ann_search(
            index_conn, project_id, basis_vector(0), model=MODEL, exclude_statuses="archived"
        )  # type: ignore[arg-type]


def test_graph_expansion_status_filter_and_opt_out(index_conn) -> None:
    project_id = seed_project(index_conn, uuid4().hex)
    seed = seed_node(index_conn, project_id, "seed")
    archived = seed_node(index_conn, project_id, "archived", status="archived")
    active = seed_node(index_conn, project_id, "active")
    seed_edge(index_conn, project_id, seed, archived)
    seed_edge(index_conn, project_id, seed, active)

    default = k_hop_expansion(index_conn, project_id, [seed], hops=1)
    assert {hit.node_id for hit in default} == {seed, active}

    unfiltered = k_hop_expansion(index_conn, project_id, [seed], hops=1, exclude_statuses=())
    assert {hit.node_id: hit.status for hit in unfiltered} == {
        seed: "active",
        archived: "archived",
        active: "active",
    }
    assert all(isinstance(hit, GraphHit) for hit in unfiltered)

    # Excluded nodes are filtered from the output, not from the traversal: an
    # archived bridge still connects a seed to a node two hops away.
    far = seed_node(index_conn, project_id, "far")
    seed_edge(index_conn, project_id, archived, far)
    bridged = k_hop_expansion(index_conn, project_id, [seed], hops=2)
    assert {hit.node_id: hit.depth for hit in bridged} == {seed: 0, active: 1, far: 2}


# --- Project scoping defense ------------------------------------------------


def test_ann_cannot_leak_a_foreign_node_through_a_cross_project_embedding(index_conn) -> None:
    project_a = seed_project(index_conn, uuid4().hex)
    project_b = seed_project(index_conn, uuid4().hex)
    node_a = seed_node(index_conn, project_a, "local")
    version_a = seed_node_version(index_conn, project_a, node_a, "local page")
    seed_embedding(index_conn, project_a, version_a, MODEL, basis_vector(0))
    node_b = seed_node(index_conn, project_b, "foreign")
    version_b = seed_node_version(index_conn, project_b, node_b, "foreign page")
    # Malformed row: the embedding claims project A but points at B's version.
    seed_embedding(index_conn, project_a, version_b, MODEL, basis_vector(0))
    # Second malformed shape: the version is in A but its node is in B.
    node_foreign = seed_node(index_conn, project_b, "foreign-node")
    version_mixed = seed_node_version(
        index_conn, project_a, node_foreign, "mixed foreign ferret page"
    )
    seed_embedding(index_conn, project_a, version_mixed, MODEL, basis_vector(0))

    hits = ann_search(index_conn, project_a, basis_vector(0), k=10, model=MODEL)

    assert [hit.node_id for hit in hits] == [node_a]
    # The full-text join is pinned the same way.
    assert fulltext_search(index_conn, project_a, "ferret") == []


# --- Bounded expansion ------------------------------------------------------


def _hub(conn) -> tuple[UUID, UUID, list[UUID]]:
    project_id = seed_project(conn, uuid4().hex)
    hub = seed_node(conn, project_id, "hub")
    leaves = [seed_node(conn, project_id, f"leaf-{index}") for index in range(6)]
    for leaf in leaves:
        seed_edge(conn, project_id, hub, leaf)
    return project_id, hub, leaves


def test_k_hop_degree_guard_bounds_hub_fan_out(index_conn) -> None:
    project_id, hub, leaves = _hub(index_conn)

    full = k_hop_expansion(index_conn, project_id, [hub], hops=1)
    assert len(full) == 7

    capped = k_hop_expansion(index_conn, project_id, [hub], hops=1, max_degree=2)
    # The guard keeps the lowest neighbour ids, deterministically.
    assert {hit.node_id for hit in capped} == {hub, *sorted(leaves)[:2]}
    assert [hit.depth for hit in capped] == [0, 1, 1]


def test_k_hop_row_cap_and_validation(index_conn) -> None:
    project_id, hub, leaves = _hub(index_conn)

    capped = k_hop_expansion(index_conn, project_id, [hub], hops=1, max_rows=3)
    assert len(capped) == 3
    assert capped[0].node_id == hub
    # Shallowest first, so the cap never drops the seed for a deeper leaf.
    assert [hit.depth for hit in capped] == [0, 1, 1]
    assert {hit.node_id for hit in capped} <= {hub, *leaves}

    # Combined caps: parameter order stays aligned, degree applies first.
    combined = k_hop_expansion(index_conn, project_id, [hub], hops=1, max_rows=10, max_degree=3)
    assert len(combined) == 4

    with pytest.raises(ValueError, match="max_rows must be positive"):
        k_hop_expansion(index_conn, project_id, [hub], max_rows=0)
    with pytest.raises(ValueError, match="max_degree must be positive"):
        k_hop_expansion(index_conn, project_id, [hub], max_degree=0)


# --- Query vector validation ------------------------------------------------


def test_ann_rejects_wrong_dimension_before_postgres(index_conn) -> None:
    project_id = seed_project(index_conn, uuid4().hex)

    with pytest.raises(ValueError, match="dimension 3, expected 384"):
        ann_search(index_conn, project_id, [1.0, 0.0, 0.0], model=MODEL)
    with pytest.raises(ValueError, match="finite"):
        ann_search(index_conn, project_id, [float("inf")] * 384, model=MODEL)


# --- Hybrid fusion switch ---------------------------------------------------


def test_hybrid_fetch_rrf_uses_fused_order(index_conn) -> None:
    project_id = seed_project(index_conn, uuid4().hex)
    first = seed_node(index_conn, project_id, "first")
    second = seed_node(index_conn, project_id, "second")
    vector_node = seed_node(index_conn, project_id, "vector")
    version = seed_node_version(index_conn, project_id, vector_node, "vector page")
    seed_embedding(index_conn, project_id, version, MODEL, basis_vector(0))

    hits = hybrid_fetch(
        index_conn,
        project_id,
        query_vector=basis_vector(0),
        seed_node_ids=[first, second],
        fusion="rrf",
        model=MODEL,
    )

    expected = rrf_fuse({"ann": hits.ann, "fts": hits.fts, "graph": hits.graph})
    assert hits.ranked == tuple(expected)
    assert hits.node_ids == [hit.node_id for hit in expected]
    # The ANN hit is also a graph seed: both streams accumulate on one hit.
    vector_hit = next(hit for hit in hits.ranked if hit.node_id == vector_node)
    assert vector_hit.per_stream_ranks["ann"] == 1
    assert set(vector_hit.per_stream_ranks) == {"ann", "graph"}
    graph_rank = vector_hit.per_stream_ranks["graph"]
    assert vector_hit.score == pytest.approx(1 / 61 + 1 / (60 + graph_rank))

    union = hybrid_fetch(index_conn, project_id, seed_node_ids=[first, second])
    assert union.ranked == ()

    with pytest.raises(ValueError, match="fusion must be"):
        hybrid_fetch(index_conn, project_id, seed_node_ids=[first], fusion="bogus")  # type: ignore[arg-type]
