"""CRM-1 P1: migration 005 + append-only conversation store (contract §a/§b).

The store is exercised through the production connection shape frozen in
contract §b.3: ``dict_row`` + ``autocommit=True`` on one shared connection.
DB tests skip cleanly without ``WIKIMIND_DB`` via the session fixtures in
``tests/conftest.py``.
"""

from __future__ import annotations

import uuid
from dataclasses import FrozenInstanceError, fields
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from wikimind.chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    EmptyMessageError,
    PromotionRefusedError,
    ProposalNotFoundError,
    SummaryWatermarkError,
)
from wikimind.chat.store import (
    CARRY_OVER_MAX_CLAIMS,
    CONTEXT_CHAR_BUDGET,
    DEFAULT_CONTEXT_TURNS,
    MAX_CONTEXT_TURNS,
    MAX_USER_TEXT_CHARS,
    PER_TURN_CHAR_CAP,
    SUMMARY_CHAR_CAP,
    SUMMARY_TRIGGER_TURNS,
    ChatProposal,
    Conversation,
    ConversationBrief,
    ConversationContext,
    Message,
    SqlConversationStore,
    StoredCitation,
)
from wikimind.db.checks import check_database
from wikimind.db.migrations import run_migrations

CLAIM_ID = UUID("12345678-1234-5678-1234-567812345678")


@pytest.fixture
def chat_conn(test_dsn: str):  # type: ignore[no-untyped-def]
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as conn:
        yield conn


@pytest.fixture
def store(chat_conn):  # type: ignore[no-untyped-def]
    return SqlConversationStore(chat_conn)


def _make_project(conn) -> UUID:  # type: ignore[no-untyped-def]
    row = conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id",
        (f"chat-{uuid.uuid4().hex[:8]}",),
    ).fetchone()
    return UUID(str(row["id"]))


@pytest.fixture
def project_id(chat_conn) -> UUID:  # type: ignore[no-untyped-def]
    return _make_project(chat_conn)


def _turn(store, project_id, conversation_id, *, n=1):  # type: ignore[no-untyped-def]
    return store.append_turn(
        project_id,
        conversation_id,
        user_content=f"question {n}?",
        turn_kind="standalone",
        assistant_content=f"answer {n}",
        standalone_question=f"question {n}?",
        tier="A",
        sufficient=True,
        citations=(StoredCitation(claim_id=str(CLAIM_ID), document_slug="paper-a"),),
    )


def _events(conn, project_id, kind=None):  # type: ignore[no-untyped-def]
    if kind is None:
        rows = conn.execute(
            "SELECT kind, data, project_id FROM events WHERE project_id = %s ORDER BY id",
            (project_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT kind, data, project_id FROM events WHERE project_id = %s AND kind = %s "
            "ORDER BY id",
            (project_id, kind),
        ).fetchall()
    return rows


# --- migration + db check -------------------------------------------------


def test_migration_005_applied_and_db_check_clean(empty_db_dsn: str) -> None:
    applied = run_migrations(empty_db_dsn)
    assert "005_conversations.sql" in applied
    assert run_migrations(empty_db_dsn) == []  # idempotent re-run, hashes verify

    sql_bytes = (Path(__file__).parents[1] / "migrations" / "005_conversations.sql").read_bytes()
    assert b"\r\n" not in sql_bytes  # LF endings

    with psycopg.connect(empty_db_dsn, autocommit=True, row_factory=dict_row) as conn:
        tables = {
            str(row["table_name"])
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name IN "
                "('conversations', 'messages', 'chat_proposals')"
            ).fetchall()
        }
        assert tables == {"conversations", "messages", "chat_proposals"}
        for table in ("conversations", "messages", "chat_proposals"):
            row = conn.execute(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = %s AND column_name = 'project_id'",
                (table,),
            ).fetchone()
            assert row["is_nullable"] == "NO"

    report = check_database(empty_db_dsn)
    assert report.exit_code == 0, report.findings


def test_db_check_null_aware_enums_only_for_turn_kind_and_tier(empty_db_dsn: str) -> None:
    run_migrations(empty_db_dsn)
    with psycopg.connect(empty_db_dsn, autocommit=True) as conn:
        project = conn.execute(
            "INSERT INTO projects (name) VALUES ('chat-check') RETURNING id"
        ).fetchone()[0]
        conversation = conn.execute(
            "INSERT INTO conversations (project_id) VALUES (%s) RETURNING id", (project,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO messages (project_id, conversation_id, seq, role, content) "
            "VALUES (%s, %s, 1, 'user', 'hello')",
            (project, conversation),
        )
    # NULL turn_kind/tier on a user row is valid and must pass the enum check.
    assert check_database(empty_db_dsn).exit_code == 0

    with psycopg.connect(empty_db_dsn, autocommit=True) as conn:
        conn.execute("ALTER TABLE messages DROP CONSTRAINT messages_role_check")
        conn.execute("UPDATE messages SET role = 'bogus'")
    report = check_database(empty_db_dsn)
    assert report.exit_code == 2
    assert any(finding.code == "enum.invalid_value" for finding in report.findings)


def _seed_chat_message(dsn: str, citations=None) -> None:  # type: ignore[no-untyped-def]
    with psycopg.connect(dsn, autocommit=True) as conn:
        project = conn.execute(
            "INSERT INTO projects (name) VALUES ('chat-corrupt') RETURNING id"
        ).fetchone()[0]
        conversation = conn.execute(
            "INSERT INTO conversations (project_id) VALUES (%s) RETURNING id", (project,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO messages (project_id, conversation_id, seq, role, content, citations) "
            "VALUES (%s, %s, 1, 'assistant', 'hello', %s)",
            (project, conversation, Jsonb([] if citations is None else citations)),
        )


@pytest.mark.parametrize(
    "bad_citations",
    [
        {},
        "x",
        123,
        ["x"],
        [{"document_slug": "p"}],
        [{"claim_id": None, "document_slug": "p"}],
        [{"claim_id": "not-a-uuid", "document_slug": "p"}],
        [{"claim_id": "ABCDEFAB-CDEF-ABCD-EFAB-CDEFABCDEFAB", "document_slug": "p"}],
    ],
    ids=[
        "object",
        "string",
        "number",
        "non-object-element",
        "missing-claim",
        "null-claim",
        "malformed-uuid",
        "uppercase-uuid",
    ],
)
def test_db_check_rejects_malformed_citation_snapshots(
    empty_db_dsn: str,
    bad_citations,  # type: ignore[no-untyped-def]
) -> None:
    run_migrations(empty_db_dsn)
    _seed_chat_message(empty_db_dsn, citations=bad_citations)
    report = check_database(empty_db_dsn)
    assert report.exit_code == 2
    assert any(finding.code == "messages.citation_claim_id" for finding in report.findings)


def test_db_check_rejects_bogus_tier_and_turn_kind(empty_db_dsn: str) -> None:
    run_migrations(empty_db_dsn)
    _seed_chat_message(empty_db_dsn)
    with psycopg.connect(empty_db_dsn, autocommit=True) as conn:
        conn.execute("ALTER TABLE messages DROP CONSTRAINT messages_tier_check")
        conn.execute("ALTER TABLE messages DROP CONSTRAINT messages_turn_kind_check")
        conn.execute("UPDATE messages SET tier = 'Z', turn_kind = 'bogus'")
    report = check_database(empty_db_dsn)
    assert report.exit_code == 2
    assert any(finding.code == "enum.invalid_value" for finding in report.findings)


def test_db_check_detects_message_without_conversation(empty_db_dsn: str) -> None:
    run_migrations(empty_db_dsn)
    _seed_chat_message(empty_db_dsn)
    with psycopg.connect(empty_db_dsn, autocommit=True) as conn:
        fk_name = conn.execute(
            "SELECT constraint_name FROM information_schema.table_constraints "
            "WHERE table_name = 'messages' AND constraint_type = 'FOREIGN KEY'"
        ).fetchone()[0]
        conn.execute(
            sql.SQL("ALTER TABLE messages DROP CONSTRAINT {}").format(sql.Identifier(fk_name))
        )
        conn.execute("UPDATE messages SET conversation_id = %s", (uuid.uuid4(),))
    report = check_database(empty_db_dsn)
    assert report.exit_code == 2
    assert any(finding.code == "orphan.rows" for finding in report.findings)


# --- round-trip / citations -----------------------------------------------


def test_round_trip_create_append_load_context(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id, title="Research")
    assert conv.project_id == project_id
    assert conv.status == "active"
    assert conv.summary is None and conv.summary_through_seq == 0
    assert conv.brief == ConversationBrief()

    user_msg, assistant_msg = _turn(store, project_id, conv.id, n=1)
    assert (user_msg.seq, assistant_msg.seq) == (1, 2)
    assert user_msg.role == "user" and user_msg.turn_kind == "standalone"
    assert user_msg.tier is None and user_msg.sufficient is None
    assert user_msg.standalone_question is None and user_msg.citations == ()
    assert assistant_msg.role == "assistant" and assistant_msg.tier == "A"
    assert assistant_msg.sufficient is True
    assert assistant_msg.standalone_question == "question 1?"
    assert assistant_msg.citations == (
        StoredCitation(claim_id=str(CLAIM_ID), document_slug="paper-a"),
    )

    ctx = store.load_context(project_id, conv.id)
    assert ctx.conversation.id == conv.id
    assert ctx.summary is None
    assert [m.seq for m in ctx.messages] == [1, 2]

    _turn(store, project_id, conv.id, n=2)
    ctx = store.load_context(project_id, conv.id)
    assert [m.seq for m in ctx.messages] == [1, 2, 3, 4]


def test_citation_claim_id_canonicalised_lowercase(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    upper = StoredCitation(claim_id=str(CLAIM_ID).upper(), document_slug="paper-a")
    msg = store.append_message(
        project_id, conv.id, role="assistant", content="a", tier="A", citations=(upper,)
    )
    assert msg.citations[0].claim_id == str(CLAIM_ID)
    row = chat_conn.execute("SELECT citations FROM messages WHERE id = %s", (msg.id,)).fetchone()
    assert row["citations"] == [{"claim_id": str(CLAIM_ID), "document_slug": "paper-a"}]


# --- isolation -------------------------------------------------------------


def test_isolation_between_conversations_and_projects(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    other_project = _make_project(chat_conn)
    conv_a = store.create_conversation(project_id)
    conv_b = store.create_conversation(project_id)
    conv_other = store.create_conversation(other_project)
    _turn(store, project_id, conv_a.id, n=1)
    _turn(store, project_id, conv_b.id, n=2)

    assert [m.content for m in store.load_context(project_id, conv_a.id).messages] == [
        "question 1?",
        "answer 1",
    ]
    # Cross-project ids behave as "not found" everywhere.
    assert store.get_conversation(other_project, conv_a.id) is None
    with pytest.raises(ConversationNotFoundError):
        store.load_context(other_project, conv_a.id)
    with pytest.raises(ConversationNotFoundError):
        store.list_messages(other_project, conv_a.id)
    with pytest.raises(ConversationNotFoundError):
        store.append_message(other_project, conv_a.id, role="user", content="x")
    with pytest.raises(ConversationNotFoundError):
        store.update_summary(other_project, conv_a.id, summary="s", summary_through_seq=2)
    assert store.get_conversation(project_id, conv_other.id) is None
    assert store.list_conversations(other_project)[0].id == conv_other.id


# --- append-only + audit + seq --------------------------------------------


def test_append_only_no_mutation_api(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id)
    # The public API surface is exactly the §b.3 protocol — no mutation methods.
    public_api = {name for name in dir(store) if not name.startswith("_")}
    assert public_api == {
        "append_message",
        "append_turn",
        "archive_conversation",
        "create_conversation",
        "create_proposal",
        "decide_proposal",
        "get_conversation",
        "get_proposal",
        "list_conversations",
        "list_messages",
        "list_proposals",
        "load_context",
        "update_brief",
        "update_summary",
    }
    assert [m.seq for m in store.list_messages(project_id, conv.id)] == [1, 2]


def test_audit_events_one_per_append(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    created = _events(chat_conn, project_id, "conversation.created")
    assert len(created) == 1
    assert created[0]["data"] == {"conversation_id": str(conv.id), "title": ""}
    assert str(created[0]["project_id"]) == str(project_id)

    user_msg, assistant_msg = _turn(store, project_id, conv.id)
    appended = _events(chat_conn, project_id, "conversation.message_appended")
    assert len(appended) == 2
    assert appended[0]["data"] == {
        "conversation_id": str(conv.id),
        "message_id": str(user_msg.id),
        "seq": user_msg.seq,
        "role": "user",
    }
    assert appended[1]["data"] == {
        "conversation_id": str(conv.id),
        "message_id": str(assistant_msg.id),
        "seq": assistant_msg.seq,
        "role": "assistant",
    }
    assert all(str(row["project_id"]) == str(project_id) for row in appended)


def test_seq_monotone_distinct_across_appends(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    seqs = [
        store.append_message(project_id, conv.id, role="user", content=f"m{i}").seq
        for i in range(3)
    ]
    user_msg, assistant_msg = _turn(store, project_id, conv.id)
    seqs += [user_msg.seq, assistant_msg.seq]
    assert seqs == [1, 2, 3, 4, 5]


# --- validation ------------------------------------------------------------


def test_blank_content_rejected(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    with pytest.raises(EmptyMessageError):
        store.append_message(project_id, conv.id, role="user", content="   ")
    with pytest.raises(EmptyMessageError):
        store.append_turn(
            project_id,
            conv.id,
            user_content="q",
            turn_kind="standalone",
            assistant_content="",
            standalone_question="q",
            tier="A",
            sufficient=True,
        )
    assert store.list_messages(project_id, conv.id) == []


def test_domain_and_role_scoped_validation(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    with pytest.raises(ChatStoreError):
        store.append_message(project_id, conv.id, role="bogus", content="x")
    with pytest.raises(ChatStoreError):
        store.append_message(project_id, conv.id, role="assistant", content="x", tier="Z")
    with pytest.raises(ChatStoreError):
        store.append_message(project_id, conv.id, role="user", content="x", turn_kind="bogus")
    # tier / sufficient / standalone_question are assistant-only.
    with pytest.raises(ChatStoreError):
        store.append_message(project_id, conv.id, role="user", content="x", tier="A")
    with pytest.raises(ChatStoreError):
        store.append_message(project_id, conv.id, role="user", content="x", sufficient=True)
    with pytest.raises(ChatStoreError):
        store.append_message(
            project_id, conv.id, role="user", content="x", standalone_question="q?"
        )
    # Citations are assistant-only too.
    with pytest.raises(ChatStoreError):
        store.append_message(
            project_id,
            conv.id,
            role="user",
            content="x",
            citations=(StoredCitation(claim_id=str(CLAIM_ID), document_slug="p"),),
        )
    with pytest.raises(ChatStoreError):
        store.append_message(
            project_id,
            conv.id,
            role="system",
            content="x",
            citations=(StoredCitation(claim_id=str(CLAIM_ID), document_slug="p"),),
        )
    assert store.list_messages(project_id, conv.id) == []


def test_citation_validation(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    with pytest.raises(ChatStoreError):
        store.append_message(
            project_id,
            conv.id,
            role="assistant",
            content="x",
            citations=(StoredCitation(claim_id="not-a-uuid", document_slug="p"),),
        )
    with pytest.raises(ChatStoreError):
        store.append_message(
            project_id,
            conv.id,
            role="assistant",
            content="x",
            citations=(StoredCitation(claim_id=str(CLAIM_ID), document_slug=""),),
        )
    assert store.list_messages(project_id, conv.id) == []


def test_unknown_project_and_conversation(store) -> None:  # type: ignore[no-untyped-def]
    unknown_project = uuid.uuid4()
    with pytest.raises(ChatStoreError):
        store.create_conversation(unknown_project)
    with pytest.raises(ConversationNotFoundError):
        store.append_message(unknown_project, uuid.uuid4(), role="user", content="x")


def test_malformed_ids_are_not_found_not_raw_errors(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    assert store.get_conversation(project_id, "not-a-uuid") is None  # type: ignore[arg-type]
    assert store.get_proposal(project_id, "not-a-uuid") is None  # type: ignore[arg-type]
    with pytest.raises(ConversationNotFoundError):
        store.load_context(project_id, "not-a-uuid")  # type: ignore[arg-type]
    with pytest.raises(ConversationNotFoundError):
        store.append_message(project_id, "not-a-uuid", role="user", content="x")  # type: ignore[arg-type]
    with pytest.raises(ProposalNotFoundError):
        store.decide_proposal(project_id, "not-a-uuid", decision="applied")  # type: ignore[arg-type]
    assert store.get_conversation(project_id, conv.id).id == conv.id


def test_append_turn_is_atomic_on_failure(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    with pytest.raises(ChatStoreError):
        store.append_turn(
            project_id,
            conv.id,
            user_content="q?",
            turn_kind="standalone",
            assistant_content="a",
            standalone_question="q?",
            tier="A",
            sufficient=True,
            citations=(StoredCitation(claim_id="bad", document_slug="p"),),
        )
    assert store.list_messages(project_id, conv.id) == []


def test_append_turn_rolls_back_on_mid_transaction_failure(
    store,
    project_id,
    chat_conn,
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    conv = store.create_conversation(project_id)
    original_insert = SqlConversationStore._insert_message
    calls = {"n": 0}

    def flaky_insert(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 2:  # fail the assistant insert, after the user insert
            raise psycopg.Error("simulated mid-transaction failure")
        return original_insert(self, *args, **kwargs)

    monkeypatch.setattr(SqlConversationStore, "_insert_message", flaky_insert)
    with pytest.raises(ChatStoreError):
        _turn(store, project_id, conv.id)
    monkeypatch.undo()

    # Neither message nor its audit event persisted: one transaction rolled back.
    assert store.list_messages(project_id, conv.id) == []
    assert _events(chat_conn, project_id, "conversation.message_appended") == []


def test_system_role_permitted_by_protocol(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    msg = store.append_message(project_id, conv.id, role="system", content="note")
    assert msg.role == "system" and msg.turn_kind is None and msg.tier is None


# --- summary watermark ------------------------------------------------------


def test_update_summary_and_load_context_watermark(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, n=1)  # seqs 1,2
    _turn(store, project_id, conv.id, n=2)  # seqs 3,4

    updated = store.update_summary(
        project_id, conv.id, summary="summary of turn 1", summary_through_seq=2
    )
    assert updated.summary == "summary of turn 1"
    assert updated.summary_through_seq == 2

    ctx = store.load_context(project_id, conv.id)
    assert ctx.summary == "summary of turn 1"
    assert [m.seq for m in ctx.messages] == [3, 4]


def test_summary_watermark_predicate(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, n=1)  # seqs 1 (user), 2 (assistant)
    _turn(store, project_id, conv.id, n=2)  # seqs 3 (user), 4 (assistant)

    with pytest.raises(SummaryWatermarkError):
        store.update_summary(project_id, conv.id, summary="  ", summary_through_seq=2)
    with pytest.raises(SummaryWatermarkError):
        store.update_summary(project_id, conv.id, summary="s", summary_through_seq=0)
    with pytest.raises(SummaryWatermarkError):
        store.update_summary(project_id, conv.id, summary="s", summary_through_seq=99)
    with pytest.raises(SummaryWatermarkError):  # seq 1 is a user message
        store.update_summary(project_id, conv.id, summary="s", summary_through_seq=1)

    store.update_summary(project_id, conv.id, summary="s1", summary_through_seq=2)
    with pytest.raises(SummaryWatermarkError):  # == watermark, identical text
        store.update_summary(project_id, conv.id, summary="s1", summary_through_seq=2)

    store.update_summary(project_id, conv.id, summary="s3", summary_through_seq=4)
    with pytest.raises(SummaryWatermarkError):  # < current watermark
        store.update_summary(project_id, conv.id, summary="back", summary_through_seq=2)
    # == watermark with different text is allowed.
    updated = store.update_summary(project_id, conv.id, summary="s4", summary_through_seq=4)
    assert updated.summary == "s4"


# --- load_context window rules ----------------------------------------------


def test_load_context_no_amnesia_and_trims(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    for n in (1, 2, 3):
        _turn(store, project_id, conv.id, n=n)
    # max_turns=1 must not drop unsummarised history (no-amnesia rule).
    ctx = store.load_context(project_id, conv.id, max_turns=1)
    assert [m.seq for m in ctx.messages] == [1, 2, 3, 4, 5, 6]

    # Orphan leading assistant + trailing unpaired user are trimmed.
    conv2 = store.create_conversation(project_id)
    store.append_message(project_id, conv2.id, role="assistant", content="orphan")
    _turn(store, project_id, conv2.id, n=9)
    store.append_message(project_id, conv2.id, role="user", content="unpaired")
    ctx2 = store.load_context(project_id, conv2.id)
    assert [(m.seq, m.role) for m in ctx2.messages] == [(2, "user"), (3, "assistant")]

    # A leading system row (manual append) must not break starts-at-a-user.
    conv3 = store.create_conversation(project_id)
    store.append_message(project_id, conv3.id, role="system", content="note")
    _turn(store, project_id, conv3.id, n=10)
    ctx3 = store.load_context(project_id, conv3.id)
    assert [(m.seq, m.role) for m in ctx3.messages] == [(2, "user"), (3, "assistant")]


def test_load_context_hard_cap(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    for n in range(1, 56):
        _turn(store, project_id, conv.id, n=n)
    ctx = store.load_context(project_id, conv.id, max_turns=1)
    assert len(ctx.messages) == 2 * MAX_CONTEXT_TURNS
    assert ctx.messages[0].seq == (55 - MAX_CONTEXT_TURNS) * 2 + 1
    assert ctx.messages[0].role == "user"


# --- archived matrix --------------------------------------------------------


def test_archived_matrix_and_idempotent_archive(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id)
    proposal = store.create_proposal(project_id, conv.id, kind="summary", payload={"summary": "s"})

    archived = store.archive_conversation(project_id, conv.id)
    assert archived.status == "archived"
    assert store.get_conversation(project_id, conv.id).status == "archived"
    assert [m.seq for m in store.load_context(project_id, conv.id).messages] == [1, 2]
    assert [m.seq for m in store.list_messages(project_id, conv.id)] == [1, 2]

    with pytest.raises(ConversationNotFoundError):
        store.append_message(project_id, conv.id, role="user", content="x")
    with pytest.raises(ConversationNotFoundError):
        _turn(store, project_id, conv.id, n=99)
    with pytest.raises(ConversationNotFoundError):
        store.update_summary(project_id, conv.id, summary="s", summary_through_seq=2)
    with pytest.raises(ConversationNotFoundError):
        store.update_brief(project_id, conv.id, ConversationBrief(question="q"))
    with pytest.raises(ConversationNotFoundError):
        store.create_proposal(project_id, conv.id, kind="summary", payload={})
    with pytest.raises(ConversationNotFoundError):
        store.decide_proposal(project_id, proposal.id, decision="applied")

    again = store.archive_conversation(project_id, conv.id)
    assert again.status == "archived"
    assert len(_events(chat_conn, project_id, "conversation.archived")) == 1

    assert store.list_conversations(project_id) == []
    assert [c.id for c in store.list_conversations(project_id, include_archived=True)] == [conv.id]


# --- list paging ------------------------------------------------------------


def test_list_conversations_order_and_clamps(store, project_id) -> None:  # type: ignore[no-untyped-def]
    convs = [store.create_conversation(project_id, title=f"t{i}") for i in range(3)]
    _turn(store, project_id, convs[0].id)  # most recently updated first

    listed = store.list_conversations(project_id)
    assert {c.id for c in listed} == {c.id for c in convs}
    assert listed[0].id == convs[0].id  # most recently updated first

    assert len(store.list_conversations(project_id, limit=0)) == 1  # clamped to 1
    assert len(store.list_conversations(project_id, limit=999)) == 3  # clamped to 200
    assert len(store.list_conversations(project_id, offset=-5)) == 3  # clamped to 0
    page = store.list_conversations(project_id, limit=2, offset=2)
    assert len(page) == 1 and page[0].id != listed[0].id


def test_list_messages_paging(store, project_id) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id, n=1)
    _turn(store, project_id, conv.id, n=2)

    assert [m.seq for m in store.list_messages(project_id, conv.id, after_seq=2)] == [3, 4]
    assert [m.seq for m in store.list_messages(project_id, conv.id, limit=0)] == [1]
    assert len(store.list_messages(project_id, conv.id, limit=99999)) == 4


def test_list_upper_clamps(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    chat_conn.execute(
        "INSERT INTO messages (project_id, conversation_id, seq, role, content) "
        "SELECT %s, %s, gs, 'user', 'm' || gs FROM generate_series(1, 1001) AS gs",
        (project_id, conv.id),
    )
    messages = store.list_messages(project_id, conv.id, limit=99999)
    assert len(messages) == 1000  # clamped to 1000, not 1001
    assert messages[0].seq == 1 and messages[-1].seq == 1000

    chat_conn.execute(
        "INSERT INTO conversations (project_id, title) "
        "SELECT %s, 'c' || gs FROM generate_series(1, 201) AS gs",
        (project_id,),
    )
    assert len(store.list_conversations(project_id, limit=999)) == 200  # clamped to 200


# --- brief ------------------------------------------------------------------


def test_update_brief_round_trip(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    brief = ConversationBrief(
        question="q?",
        findings=("f1",),
        contradictions=("a contradicts b",),
        gaps=("g1",),
        sources=("paper-a",),
    )
    updated = store.update_brief(project_id, conv.id, brief)
    assert updated.brief == brief
    assert store.get_conversation(project_id, conv.id).brief == brief

    row = chat_conn.execute("SELECT brief FROM conversations WHERE id = %s", (conv.id,)).fetchone()
    assert row["brief"] == {
        "question": "q?",
        "findings": ["f1"],
        "contradictions": ["a contradicts b"],
        "gaps": ["g1"],
        "sources": ["paper-a"],
    }
    assert len(_events(chat_conn, project_id, "conversation.brief_updated")) == 1


# --- proposals ---------------------------------------------------------------


def test_proposal_lifecycle_and_supersession(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    _turn(store, project_id, conv.id)
    payload = {"summary": "s", "summary_through_seq": 2, "memory_node_id": None}

    first = store.create_proposal(project_id, conv.id, kind="summary", payload=payload)
    assert first.status == "pending" and first.decided_at is None
    assert store.get_proposal(project_id, first.id).payload == payload

    second = store.create_proposal(project_id, conv.id, kind="summary", payload=payload)
    superseded = store.get_proposal(project_id, first.id)
    assert superseded.status == "superseded"
    assert superseded.decided_at is None  # supersession is not a user decision

    node_id = uuid.uuid4()
    decided = store.decide_proposal(
        project_id, second.id, decision="applied", applied_node_id=node_id
    )
    assert decided.status == "applied"
    assert decided.applied_node_id == node_id
    assert decided.decided_at is not None

    with pytest.raises(ChatStoreError):  # non-pending
        store.decide_proposal(project_id, second.id, decision="rejected")
    with pytest.raises(ChatStoreError):  # bad decision
        store.decide_proposal(project_id, second.id, decision="maybe")
    with pytest.raises(ProposalNotFoundError):
        store.decide_proposal(project_id, uuid.uuid4(), decision="applied")
    assert store.get_proposal(project_id, uuid.uuid4()) is None

    # different kind does not supersede
    other_kind = store.create_proposal(
        project_id, conv.id, kind="synthesis", payload={"title": "t"}
    )
    assert store.get_proposal(project_id, other_kind.id).status == "pending"
    pending = store.list_proposals(project_id, conv.id, status="pending")
    assert [p.id for p in pending] == [other_kind.id]
    assert len(store.list_proposals(project_id, conv.id)) == 3

    decided_events = _events(chat_conn, project_id, "conversation.proposal_decided")
    assert decided_events[-1]["data"] == {"proposal_id": str(second.id), "status": "applied"}


def test_proposal_validation_and_cross_project(store, project_id, chat_conn) -> None:  # type: ignore[no-untyped-def]
    conv = store.create_conversation(project_id)
    other_project = _make_project(chat_conn)
    proposal = store.create_proposal(project_id, conv.id, kind="summary", payload={"summary": "s"})
    assert store.get_proposal(other_project, proposal.id) is None
    with pytest.raises(ProposalNotFoundError):
        store.decide_proposal(other_project, proposal.id, decision="applied")
    with pytest.raises(ChatStoreError):
        store.create_proposal(project_id, conv.id, kind="bogus", payload={})
    with pytest.raises(ConversationNotFoundError):
        store.create_proposal(project_id, uuid.uuid4(), kind="summary", payload={})
    # Missing/cross-project conversation lists as empty (pinned decision).
    assert store.list_proposals(project_id, uuid.uuid4()) == []
    assert store.list_proposals(other_project, conv.id) == []


# --- contract constants / types ----------------------------------------------


def test_section_f_constants_live_in_store() -> None:
    assert DEFAULT_CONTEXT_TURNS == 12
    assert MAX_CONTEXT_TURNS == 50
    assert CONTEXT_CHAR_BUDGET == 12000
    assert PER_TURN_CHAR_CAP == 2000
    assert SUMMARY_CHAR_CAP == 4000
    assert SUMMARY_TRIGGER_TURNS == 20
    assert CARRY_OVER_MAX_CLAIMS == 20
    assert MAX_USER_TEXT_CHARS == 4000


def test_dataclasses_frozen_and_error_hierarchy() -> None:
    now = datetime.now(UTC)
    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        title="",
        status="active",
        summary=None,
        summary_through_seq=0,
        brief=ConversationBrief(),
        created_at=now,
        updated_at=now,
    )
    samples = [
        StoredCitation(claim_id="c", document_slug="d"),
        ConversationBrief(),
        conversation,
        Message(
            id=uuid.uuid4(),
            project_id=conversation.project_id,
            conversation_id=conversation.id,
            seq=1,
            role="user",
            content="x",
            turn_kind=None,
            standalone_question=None,
            tier=None,
            sufficient=None,
            citations=(),
            created_at=now,
        ),
        ConversationContext(conversation=conversation, summary=None, messages=()),
        ChatProposal(
            id=uuid.uuid4(),
            project_id=conversation.project_id,
            conversation_id=conversation.id,
            kind="summary",
            status="pending",
            payload={},
            applied_node_id=None,
            created_at=now,
            decided_at=None,
        ),
    ]
    for sample in samples:
        assert not hasattr(sample, "__dict__")  # slots=True
        with pytest.raises(FrozenInstanceError):
            setattr(sample, fields(sample)[0].name, None)
    assert issubclass(ConversationNotFoundError, ChatStoreError)
    assert issubclass(SummaryWatermarkError, ChatStoreError)
    assert issubclass(EmptyMessageError, ChatStoreError)
    assert issubclass(ProposalNotFoundError, ChatStoreError)
    assert issubclass(PromotionRefusedError, ChatStoreError)
