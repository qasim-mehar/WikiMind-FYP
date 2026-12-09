"""DB tests for the serve read API (skipped without ``WIKIMIND_DB``).

The seed helpers here are also imported by the serve read-only, OKF, and CLI
tests, so they build one well-formed project graph: two documents, one
citation node owning three claims, one entity page with a shuffled claim
ledger, one concept node, and one provenance-bearing typed edge.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from wikimind.serve import api
from wikimind.serve.errors import InvalidRequestError, NotFoundError
from wikimind.serve.okf import export_node_okf

ENTITY_SLUG = "entity/transformer-architecture"


@dataclass(frozen=True)
class SeededGraph:
    """Ids of one seeded project graph."""

    project_id: UUID
    project_name: str
    document_one: UUID
    document_two: UUID
    citation_node: UUID
    entity_node: UUID
    concept_node: UUID
    claims: tuple[UUID, ...]
    ledger_order: tuple[UUID, ...]
    edge: UUID


def seed_project(conn: psycopg.Connection, name: str | None = None) -> tuple[UUID, str]:
    project_name = name or f"serve-{uuid4().hex[:10]}"
    row = conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id", (project_name,)
    ).fetchone()
    return UUID(str(row[0])), project_name


def seed_document(conn: psycopg.Connection, project_id: UUID, source_uri: str) -> UUID:
    digest = hashlib.sha256(uuid4().bytes).hexdigest()
    row = conn.execute(
        """
        INSERT INTO documents
            (project_id, sha256, source_uri, parser, prompt_version, model, schema_version)
        VALUES (%s, %s, %s, 'text', 'parse-v1', 'fake', 'v1')
        RETURNING id
        """,
        (project_id, digest, source_uri),
    ).fetchone()
    return UUID(str(row[0]))


def seed_channel(conn: psycopg.Connection, project_id: UUID, document_id: UUID, text: str) -> str:
    channel_id = f"ch-{uuid4().hex[:12]}"
    conn.execute(
        """
        INSERT INTO channels (id, project_id, document_id, kind, ordinal, raw_text)
        VALUES (%s, %s, %s, 'section', 0, %s)
        """,
        (channel_id, project_id, document_id, text),
    )
    return channel_id


def seed_node(
    conn: psycopg.Connection,
    project_id: UUID,
    slug: str,
    *,
    node_type: str = "entity",
    status: str = "active",
) -> UUID:
    row = conn.execute(
        "INSERT INTO nodes (project_id, slug, node_type, status) VALUES (%s, %s, %s, %s) "
        "RETURNING id",
        (project_id, slug, node_type, status),
    ).fetchone()
    return UUID(str(row[0]))


def seed_version(
    conn: psycopg.Connection, project_id: UUID, node_id: UUID, rendered_text: str
) -> UUID:
    row = conn.execute(
        "INSERT INTO node_versions (project_id, node_id, version, rendered_text) "
        "VALUES (%s, %s, 1, %s) RETURNING id",
        (project_id, node_id, rendered_text),
    ).fetchone()
    version_id = UUID(str(row[0]))
    conn.execute("UPDATE nodes SET current_version_id = %s WHERE id = %s", (version_id, node_id))
    return version_id


def seed_claim(
    conn: psycopg.Connection,
    project_id: UUID,
    citation_node_id: UUID,
    document_id: UUID,
    channel_id: str,
    text: str,
) -> UUID:
    row = conn.execute(
        """
        INSERT INTO claims
            (project_id, citation_node_id, channel_id, document_id,
             anchor_quote, anchor_span, text)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            project_id,
            citation_node_id,
            channel_id,
            document_id,
            text,
            Jsonb({"basis": "raw", "start": 0, "end": len(text)}),
            text,
        ),
    ).fetchone()
    return UUID(str(row[0]))


def seed_ledger_block(
    conn: psycopg.Connection, project_id: UUID, node_id: UUID, claim_id: UUID, position: int
) -> None:
    conn.execute(
        "INSERT INTO ledger_blocks (project_id, node_id, claim_id, position, block_type) "
        "VALUES (%s, %s, %s, %s, 'claim')",
        (project_id, node_id, claim_id, position),
    )


def seed_node_source(
    conn: psycopg.Connection, project_id: UUID, node_id: UUID, document_id: UUID
) -> None:
    conn.execute(
        "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (project_id, node_id, document_id),
    )


def seed_edge(
    conn: psycopg.Connection,
    project_id: UUID,
    src: UUID,
    dst: UUID,
    *,
    edge_type: str = "part_of",
    claim_id: UUID,
) -> UUID:
    row = conn.execute(
        "INSERT INTO edges (project_id, src_node, dst_node, edge_type) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (project_id, src, dst, edge_type),
    ).fetchone()
    edge_id = UUID(str(row[0]))
    conn.execute(
        "INSERT INTO edge_sources (project_id, edge_id, claim_id) VALUES (%s, %s, %s)",
        (project_id, edge_id, claim_id),
    )
    return edge_id


def seed_graph(
    conn: psycopg.Connection,
    *,
    name: str | None = None,
    entity_slug: str = ENTITY_SLUG,
    claim_texts: tuple[str, ...] | None = None,
    entity_status: str = "active",
) -> SeededGraph:
    """One complete project graph.

    Ledger positions are deliberately shuffled: position 0 holds
    ``claims[1]``, position 1 holds ``claims[0]``, position 2 holds
    ``claims[2]`` -- so a test asserting position order cannot pass by
    accident on claim-id order.
    """

    project_id, project_name = seed_project(conn, name)
    document_one = seed_document(conn, project_id, "/papers/attention.pdf")
    document_two = seed_document(conn, project_id, "/papers/bert.pdf")
    channel_one = seed_channel(conn, project_id, document_one, "Attention is all you need.")
    channel_two = seed_channel(conn, project_id, document_two, "BERT is bidirectional.")
    citation_node = seed_node(conn, project_id, "reference/attention", node_type="citation")
    concept_node = seed_node(conn, project_id, "concept/attention", node_type="concept")
    entity_node = seed_node(conn, project_id, entity_slug, node_type="entity", status=entity_status)

    texts = claim_texts or (
        "Attention dispenses with recurrence.",
        "The Transformer uses self-attention.",
        "Encoder and decoder stacks are composed of layers.",
    )
    claims = tuple(
        seed_claim(
            conn,
            project_id,
            citation_node,
            document_one if index % 2 == 0 else document_two,
            channel_one if index % 2 == 0 else channel_two,
            text,
        )
        for index, text in enumerate(texts)
    )
    seed_node_source(conn, project_id, citation_node, document_one)
    seed_node_source(conn, project_id, entity_node, document_one)
    seed_node_source(conn, project_id, entity_node, document_two)
    seed_version(conn, project_id, citation_node, f"reference/attention [citation]\n\n- {texts[0]}")
    seed_version(conn, project_id, entity_node, f"{entity_slug} [entity]\n\n- rendered page")
    seed_version(conn, project_id, concept_node, "concept/attention [concept]\n\n- concept page")

    ledger_order = (claims[1], claims[0], claims[2])
    for position, claim_id in enumerate(ledger_order):
        seed_ledger_block(conn, project_id, entity_node, claim_id, position)
    edge = seed_edge(conn, project_id, entity_node, concept_node, claim_id=claims[0])
    return SeededGraph(
        project_id=project_id,
        project_name=project_name,
        document_one=document_one,
        document_two=document_two,
        citation_node=citation_node,
        entity_node=entity_node,
        concept_node=concept_node,
        claims=claims,
        ledger_order=ledger_order,
        edge=edge,
    )


@pytest.fixture
def graph(db_conn):
    return seed_graph(db_conn)


def test_project_overview_counts(graph, db_conn):
    overview = api.project_overview(db_conn, graph.project_id)

    assert overview.project_name == graph.project_name
    assert overview.document_count == 2
    assert overview.claim_count == 3
    assert overview.edge_count == 1
    assert overview.node_counts_by_type["citation"] == 1
    assert overview.node_counts_by_type["entity"] == 1
    assert overview.node_counts_by_type["concept"] == 1
    assert overview.node_counts_by_type["memory"] == 0
    assert overview.node_counts_by_status["active"] == 3
    assert overview.last_activity is not None


def test_unknown_project_is_not_found(db_conn):
    missing = uuid4()
    with pytest.raises(NotFoundError):
        api.project_overview(db_conn, missing)
    with pytest.raises(NotFoundError):
        api.list_nodes(db_conn, missing)
    with pytest.raises(NotFoundError):
        api.node_card(db_conn, missing, ENTITY_SLUG)


def test_node_card_fields_are_deterministic(graph, db_conn):
    card = api.node_card(db_conn, graph.project_id, ENTITY_SLUG)
    again = api.node_card(db_conn, graph.project_id, ENTITY_SLUG)

    assert card == again
    assert card.slug == ENTITY_SLUG
    assert card.node_type == "entity"
    assert card.status == "active"
    assert card.title == "Transformer Architecture"
    # Description is the first claim in ledger order (position 0 = claims[1]).
    assert card.description == "The Transformer uses self-attention."
    assert card.claim_count == 3
    assert [claim.claim_id for claim in card.top_claims] == list(graph.ledger_order)
    assert all(claim.ref.startswith("c-") for claim in card.top_claims)
    assert [source.slug for source in card.source_documents] == ["attention", "bert"]
    assert all(
        len(source.sha256_prefix) == api.SHA256_PREFIX_CHARS for source in card.source_documents
    )
    assert card.trust == "medium"  # two source documents, no contradiction
    assert card.current_version == 1
    assert card.updated_at is not None


def test_node_card_description_is_capped(db_conn):
    long_claim = "word " * 100  # 500 chars, many word boundaries
    graph = seed_graph(
        db_conn,
        claim_texts=("short claim", long_claim.strip(), "third claim"),
    )

    card = api.node_card(db_conn, graph.project_id, ENTITY_SLUG)

    assert len(card.description) <= api.DESCRIPTION_MAX_CHARS
    assert card.description.endswith("…")
    assert card.description.startswith("word word")


def test_node_card_top_claims_is_configurable(graph, db_conn):
    card = api.node_card(db_conn, graph.project_id, ENTITY_SLUG, top_claims=1)

    assert [claim.claim_id for claim in card.top_claims] == [graph.ledger_order[0]]
    assert card.claim_count == 3
    assert api.node_card(db_conn, graph.project_id, ENTITY_SLUG, top_claims=0).top_claims == ()


def test_node_card_trust_is_low_for_contradiction(graph, db_conn):
    seed_edge(
        db_conn,
        graph.project_id,
        graph.entity_node,
        graph.concept_node,
        edge_type="contradicts",
        claim_id=graph.claims[2],
    )

    assert api.node_card(db_conn, graph.project_id, ENTITY_SLUG).trust == "low"


def test_node_card_trust_is_low_for_archived(db_conn):
    graph = seed_graph(db_conn, entity_status="archived")

    assert api.node_card(db_conn, graph.project_id, ENTITY_SLUG).trust == "low"


def test_trust_tier_table():
    assert api.trust_tier(status="active", source_count=0, contradiction_count=0) == "low"
    assert api.trust_tier(status="active", source_count=1, contradiction_count=0) == "low"
    assert api.trust_tier(status="active", source_count=2, contradiction_count=0) == "medium"
    assert api.trust_tier(status="active", source_count=5, contradiction_count=1) == "low"
    assert api.trust_tier(status="archived", source_count=5, contradiction_count=0) == "low"
    assert api.trust_tier(status="retracted", source_count=5, contradiction_count=0) == "low"


def test_cross_project_isolation(db_conn):
    alpha = seed_graph(db_conn, name=f"alpha-{uuid4().hex[:8]}")
    beta = seed_graph(
        db_conn,
        name=f"beta-{uuid4().hex[:8]}",
        claim_texts=("Beta-only claim one.", "Beta-only claim two.", "Beta-only claim three."),
    )

    alpha_card = api.node_card(db_conn, alpha.project_id, ENTITY_SLUG)
    beta_card = api.node_card(db_conn, beta.project_id, ENTITY_SLUG)
    assert alpha_card.claim_count == beta_card.claim_count == 3
    assert {claim.claim_id for claim in alpha_card.top_claims}.isdisjoint(
        {claim.claim_id for claim in beta_card.top_claims}
    )
    assert not any(claim.text.startswith("Beta-only") for claim in alpha_card.top_claims)
    assert not any(claim.text.startswith("Attention") for claim in beta_card.top_claims)

    # A claim of one project is not found through the other project.
    with pytest.raises(NotFoundError):
        api.claim_detail(db_conn, alpha.project_id, beta.claims[0])
    with pytest.raises(NotFoundError):
        api.claim_detail(db_conn, beta.project_id, alpha.claims[0])

    # Pages and edges do not cross either.
    alpha_page = api.node_page(db_conn, alpha.project_id, ENTITY_SLUG)
    assert {edge.edge_id for edge in alpha_page.edges.items} == {alpha.edge}
    beta_page = api.node_page(db_conn, beta.project_id, ENTITY_SLUG)
    assert {edge.edge_id for edge in beta_page.edges.items} == {beta.edge}

    # Listings are per project.
    alpha_nodes = api.list_nodes(db_conn, alpha.project_id, limit=api.MAX_PAGE_LIMIT)
    beta_nodes = api.list_nodes(db_conn, beta.project_id, limit=api.MAX_PAGE_LIMIT)
    assert {node.node_id for node in alpha_nodes.items}.isdisjoint(
        {node.node_id for node in beta_nodes.items}
    )


def test_node_page_pagination_is_stable(graph, db_conn):
    first = api.node_page(db_conn, graph.project_id, ENTITY_SLUG, limit=2, offset=0)
    second = api.node_page(db_conn, graph.project_id, ENTITY_SLUG, limit=2, offset=2)

    assert first.claims.total == 3
    assert first.claims.has_more is True
    assert second.claims.has_more is False
    first_ids = [claim.claim_id for claim in first.claims.items]
    second_ids = [claim.claim_id for claim in second.claims.items]
    assert first_ids == list(graph.ledger_order[:2])
    assert second_ids == [graph.ledger_order[2]]
    assert set(first_ids).isdisjoint(second_ids)
    assert first.rendered_text == f"{ENTITY_SLUG} [entity]\n\n- rendered page"
    assert first.current_version == 1

    # Re-reading the same window yields identical rows (no physical-order leak).
    assert api.node_page(db_conn, graph.project_id, ENTITY_SLUG, limit=2, offset=0) == first


def test_node_page_include_flags_and_edge_provenance(graph, db_conn):
    page = api.node_page(
        db_conn, graph.project_id, ENTITY_SLUG, include_claims=False, include_edges=True
    )

    assert page.claims is None
    assert page.edges.total == 1
    edge = page.edges.items[0]
    assert edge.edge_id == graph.edge
    assert edge.edge_type == "part_of"
    assert edge.direction == "out"
    assert edge.other_slug == "concept/attention"
    assert edge.source_claim_ids == (graph.claims[0],)
    assert edge.source_documents == ("attention",)

    only_claims = api.node_page(
        db_conn, graph.project_id, ENTITY_SLUG, include_claims=True, include_edges=False
    )
    assert only_claims.edges is None
    assert only_claims.claims.total == 3


def test_node_page_edge_pagination(graph, db_conn):
    extra = seed_node(db_conn, graph.project_id, "concept/second", node_type="concept")
    seed_edge(db_conn, graph.project_id, graph.entity_node, extra, claim_id=graph.claims[2])

    first = api.node_page(db_conn, graph.project_id, ENTITY_SLUG, limit=1, offset=0)
    second = api.node_page(db_conn, graph.project_id, ENTITY_SLUG, limit=1, offset=1)

    assert first.edges.total == 2
    assert len(first.edges.items) == len(second.edges.items) == 1
    assert first.edges.items[0].edge_id != second.edges.items[0].edge_id
    # part_of < supports? both are part_of here, so ordering falls to other slug.
    assert first.edges.items[0].other_slug == "concept/attention"
    assert second.edges.items[0].other_slug == "concept/second"


def test_claim_detail(graph, db_conn):
    claim_id = graph.claims[0]
    detail = api.claim_detail(db_conn, graph.project_id, claim_id)
    as_str = api.claim_detail(db_conn, graph.project_id, str(claim_id))

    assert detail == as_str
    assert detail.claim_id == claim_id
    assert detail.text == "Attention dispenses with recurrence."
    assert detail.anchor_quote == detail.text
    assert detail.anchor_span == {"basis": "raw", "start": 0, "end": len(detail.text)}
    assert detail.document_slug == "attention"
    assert detail.document_id == graph.document_one
    assert detail.channel_kind == "section"
    assert detail.channel_ordinal == 0
    assert detail.citation_node_slug == "reference/attention"
    assert detail.node_status == "active"
    assert detail.trust == "low"  # one source document on the citation node


def test_claim_detail_rejects_malformed_id(graph, db_conn):
    with pytest.raises(InvalidRequestError):
        api.claim_detail(db_conn, graph.project_id, "not-a-uuid")


def test_list_nodes_filters_and_validation(graph, db_conn):
    all_nodes = api.list_nodes(db_conn, graph.project_id)
    assert [node.slug for node in all_nodes.items] == [
        "concept/attention",
        ENTITY_SLUG,
        "reference/attention",
    ]
    assert all_nodes.total == 3
    assert all(node.current_version == 1 for node in all_nodes.items)

    entities = api.list_nodes(db_conn, graph.project_id, node_type="entity")
    assert [node.slug for node in entities.items] == [ENTITY_SLUG]
    active = api.list_nodes(db_conn, graph.project_id, status="active")
    assert active.total == 3

    with pytest.raises(InvalidRequestError):
        api.list_nodes(db_conn, graph.project_id, node_type="not-a-type")
    with pytest.raises(InvalidRequestError):
        api.list_nodes(db_conn, graph.project_id, status="not-a-status")
    with pytest.raises(InvalidRequestError):
        api.list_nodes(db_conn, graph.project_id, limit=0)
    with pytest.raises(InvalidRequestError):
        api.list_nodes(db_conn, graph.project_id, limit=api.MAX_PAGE_LIMIT + 1)
    with pytest.raises(InvalidRequestError):
        api.list_nodes(db_conn, graph.project_id, offset=-1)


def test_list_nodes_pagination(graph, db_conn):
    first = api.list_nodes(db_conn, graph.project_id, limit=2, offset=0)
    second = api.list_nodes(db_conn, graph.project_id, limit=2, offset=2)

    assert first.has_more is True
    assert second.has_more is False
    assert [node.slug for node in first.items] == ["concept/attention", ENTITY_SLUG]
    assert [node.slug for node in second.items] == ["reference/attention"]


def test_node_card_on_citation_node_attaches_owned_claims(graph, db_conn):
    card = api.node_card(db_conn, graph.project_id, "reference/attention")

    assert card.node_type == "citation"
    assert card.claim_count == 3  # all three claims cite this node
    assert [claim.claim_id for claim in card.top_claims] == sorted(graph.claims)


def test_node_page_of_empty_node(db_conn):
    project_id, _ = seed_project(db_conn, f"serve-empty-{uuid4().hex[:8]}")
    seed_node(db_conn, project_id, "entity/empty", node_type="entity")

    card = api.node_card(db_conn, project_id, "entity/empty")
    assert card.claim_count == 0
    assert card.top_claims == ()
    assert card.description == card.title == "Empty"
    assert card.current_version is None
    assert card.trust == "low"

    page = api.node_page(db_conn, project_id, "entity/empty")
    assert page.claims.total == 0
    assert page.claims.items == ()
    assert page.claims.has_more is False
    assert page.edges.total == 0
    assert page.edges.has_more is False
    assert page.rendered_text is None


def test_unknown_slug_is_not_found(graph, db_conn):
    with pytest.raises(NotFoundError):
        api.node_card(db_conn, graph.project_id, "entity/does-not-exist")
    with pytest.raises(NotFoundError):
        api.node_page(db_conn, graph.project_id, "entity/does-not-exist")
    with pytest.raises(NotFoundError):
        export_node_okf(db_conn, graph.project_id, "entity/does-not-exist")


def test_derive_title():
    assert api.derive_title("entity/transformer-architecture") == "Transformer Architecture"
    assert api.derive_title("concept/self_attention") == "Self Attention"
    assert api.derive_title("reference/arxiv-1706-03762") == "Arxiv 1706 03762"
