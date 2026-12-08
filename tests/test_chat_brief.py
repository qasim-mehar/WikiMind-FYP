"""CRM-1 P7: living brief computation (contract §f.4).

Pure ``build_brief`` tests run keyless/DB-free; the SQL-store tests exercise
``update_brief`` against the production dict_row shape and skip cleanly
without ``WIKIMIND_DB`` via the shared session fixtures.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from wikimind.chat.brief import build_brief, update_brief
from wikimind.chat.errors import ConversationNotFoundError
from wikimind.chat.store import (
    ConversationBrief,
    Message,
    SqlConversationStore,
    StoredCitation,
)

PROJECT_ID = UUID("11111111-1111-1111-1111-111111111111")
CONVERSATION_ID = UUID("22222222-2222-2222-2222-222222222222")
CLAIM_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
CLAIM_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def _msg(
    seq: int,
    role: str,
    content: str,
    *,
    tier: str | None = None,
    sufficient: bool | None = None,
    standalone_question: str | None = None,
    citations: tuple[StoredCitation, ...] = (),
) -> Message:
    return Message(
        id=uuid.uuid4(),
        project_id=PROJECT_ID,
        conversation_id=CONVERSATION_ID,
        seq=seq,
        role=role,
        content=content,
        turn_kind=None,
        standalone_question=standalone_question,
        tier=tier,
        sufficient=sufficient,
        citations=citations,
        created_at=datetime.now(UTC),
    )


def _cite(claim: UUID, slug: str) -> StoredCitation:
    return StoredCitation(claim_id=str(claim), document_slug=slug)


# --- pure build_brief ----------------------------------------------------------


def test_build_brief_grows_turn_over_turn() -> None:
    messages = (
        _msg(1, "user", "What is X?"),
        _msg(
            2,
            "assistant",
            "X is a thing.",
            tier="A",
            sufficient=True,
            standalone_question="What is X?",
            citations=(_cite(CLAIM_A, "paper-a"),),
        ),
        _msg(3, "user", "and its limitations?"),
        _msg(
            4,
            "assistant",
            "Generally speaking things have limits.",
            tier="C",
            sufficient=False,
            standalone_question="What are the limitations of X?",
        ),
        _msg(5, "user", "Compare X and Y?"),
        _msg(
            6,
            "assistant",
            "X and Y differ in cost.",
            tier="B",
            sufficient=False,
            standalone_question="Compare X and Y?",
            citations=(_cite(CLAIM_B, "paper-b"),),
        ),
    )

    brief = build_brief(messages)

    assert brief.question == "Compare X and Y?"
    # Tier A/B assistant content verbatim; tier C general text is not a finding.
    assert brief.findings == ("X is a thing.", "X and Y differ in cost.")
    # Insufficient retrieval turns (C and B) record their standalone question.
    assert brief.gaps == ("What are the limitations of X?", "Compare X and Y?")
    assert brief.sources == ("paper-a", "paper-b")
    assert brief.contradictions == ()


def test_build_brief_dedupes_repeated_turns() -> None:
    turn = (
        _msg(1, "user", "What is X?"),
        _msg(
            2,
            "assistant",
            "X is a thing.",
            tier="A",
            sufficient=True,
            standalone_question="What is X?",
            citations=(_cite(CLAIM_A, "paper-a"),),
        ),
    )
    repeated = turn + (
        _msg(3, "user", "What is X?"),
        _msg(
            4,
            "assistant",
            "X is a thing.",
            tier="A",
            sufficient=True,
            standalone_question="What is X?",
            citations=(_cite(CLAIM_A, "paper-a"),),
        ),
    )

    brief = build_brief(repeated)

    assert brief.findings == ("X is a thing.",)
    assert brief.sources == ("paper-a",)


def test_build_brief_preserves_existing_entries_append_only() -> None:
    existing = ConversationBrief(
        question="seeded?",
        findings=("an older finding",),
        contradictions=("paper-a contradicts paper-b",),
        gaps=("an older gap?",),
        sources=("paper-z",),
    )
    messages = (
        _msg(1, "user", "What is X?"),
        _msg(
            2,
            "assistant",
            "X is a thing.",
            tier="A",
            sufficient=True,
            standalone_question="What is X?",
            citations=(_cite(CLAIM_A, "paper-a"),),
        ),
    )

    brief = build_brief(messages, existing)

    assert brief.findings == ("an older finding", "X is a thing.")
    assert brief.contradictions == ("paper-a contradicts paper-b",)
    assert brief.gaps == ("an older gap?",)
    assert brief.sources == ("paper-z", "paper-a")


def test_build_brief_contradiction_entries_deduped_never_overwritten() -> None:
    existing = ConversationBrief(contradictions=("paper-a contradicts paper-b",))

    brief = build_brief(
        (),
        existing,
        contradiction_entries=("paper-a contradicts paper-b", "paper-c contradicts paper-d"),
    )

    assert brief.contradictions == (
        "paper-a contradicts paper-b",
        "paper-c contradicts paper-d",
    )


def test_build_brief_question_falls_back_to_raw_user_text() -> None:
    messages = (
        _msg(1, "user", "raw follow-up?"),
        _msg(2, "assistant", "an answer", tier="meta", sufficient=True),
    )

    assert build_brief(messages).question == "raw follow-up?"


def test_build_brief_meta_and_clarify_never_gap() -> None:
    messages = (
        _msg(1, "user", "summarise above"),
        _msg(2, "assistant", "summary", tier="meta", sufficient=True),
        _msg(3, "user", "its what?"),
        _msg(
            4,
            "assistant",
            "Which topic do you mean?",
            tier="clarify",
            sufficient=False,
            standalone_question="its what?",
        ),
    )

    brief = build_brief(messages)

    assert brief.gaps == ()
    assert brief.findings == ()


# --- DB-backed update_brief ----------------------------------------------------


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
        (f"brief-{uuid.uuid4().hex[:8]}",),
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
    """Insert one document/citation-node/claim; return (claim_id, citation_node_id)."""

    marker = uuid.uuid4().hex
    document_id = conn.execute(
        "INSERT INTO documents (project_id, sha256, source_uri, parser, "
        "prompt_version, model, schema_version) VALUES (%s, %s, %s, 'test', 'p', 'm', 'v1') "
        "RETURNING id",
        (
            project_id,
            hashlib.sha256(marker.encode()).hexdigest(),
            f"papers/{slug}.pdf",
        ),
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
    return UUID(str(claim_id)), UUID(str(node_id))


def test_update_brief_round_trip_and_idempotent(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1, citations=(_cite(CLAIM_A, "paper-a"),))
    _turn(
        store,
        project_id,
        conv.id,
        2,
        citations=(_cite(CLAIM_B, "paper-b"),),
        tier="C",
        sufficient=False,
    )

    updated = update_brief(store, project_id, conv.id)

    assert updated.brief.question == "question 2?"
    assert updated.brief.findings == ("answer 1",)
    assert updated.brief.gaps == ("question 2?",)
    assert updated.brief.sources == ("paper-a", "paper-b")
    assert store.get_conversation(project_id, conv.id).brief == updated.brief

    again = update_brief(store, project_id, conv.id)
    assert again.brief == updated.brief


def test_update_brief_detects_contradicts_edge_across_turns(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    claim_a, node_a = _seed_claim(chat_conn, project_id, slug="paper-a", text="A says x.")
    claim_b, node_b = _seed_claim(chat_conn, project_id, slug="paper-b", text="B says not x.")
    edge_id = chat_conn.execute(
        "INSERT INTO edges (project_id, src_node, dst_node, edge_type) "
        "VALUES (%s, %s, %s, 'contradicts') RETURNING id",
        (project_id, node_a, node_b),
    ).fetchone()["id"]
    for claim_id in (claim_a, claim_b):
        chat_conn.execute(
            "INSERT INTO edge_sources (project_id, edge_id, claim_id) VALUES (%s, %s, %s)",
            (project_id, edge_id, claim_id),
        )

    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1, citations=(_cite(claim_a, "paper-a"),))
    assert update_brief(store, project_id, conv.id).brief.contradictions == ()

    _turn(store, project_id, conv.id, 2, citations=(_cite(claim_b, "paper-b"),))
    brief = update_brief(store, project_id, conv.id).brief
    # The contradiction appears alongside (not overwriting) earlier findings.
    assert brief.contradictions == ("paper-a contradicts paper-b",)
    assert brief.findings == ("answer 1", "answer 2")

    # Citation order does not flip the direction: the edge src contradicts dst.
    conv2 = store.create_conversation(project_id)
    _turn(store, project_id, conv2.id, 1, citations=(_cite(claim_b, "paper-b"),))
    _turn(store, project_id, conv2.id, 2, citations=(_cite(claim_a, "paper-a"),))
    assert update_brief(store, project_id, conv2.id).brief.contradictions == (
        "paper-a contradicts paper-b",
    )


def test_update_brief_missing_and_archived(store, project_id) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ConversationNotFoundError):
        update_brief(store, project_id, uuid.uuid4())

    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, 1)
    store.archive_conversation(project_id, conv.id)
    with pytest.raises(ConversationNotFoundError):
        update_brief(store, project_id, conv.id)
