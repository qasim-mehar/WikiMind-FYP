"""CRM-1 P6 CLI conversation tests (contract §d.2).

DB-backed cases drive the REAL Typer entry point against a template-spawned
database with scripted fakes (Ruling 23 template, as in
``test_qa_remediation``): the drafter is a shared scripted ``FakeLLM`` queue
across invocations and the embedder is a fixed basis-vector fake. No keys,
no network. Pure unit tests cover the REPL loop, display titles and the
wire/human renderers without a DB. DB cases skip cleanly without
``WIKIMIND_DB`` via the conftest session fixtures.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
from index_seed import (
    basis_vector,
    seed_edge,
    seed_embedding,
    seed_node,
    seed_node_version,
)
from psycopg.rows import dict_row
from typer.testing import CliRunner

from wikimind.chat.errors import ConversationNotFoundError
from wikimind.chat.promote import propose_synthesis
from wikimind.chat.store import (
    Conversation,
    ConversationBrief,
    Message,
    SqlConversationStore,
    StoredCitation,
)
from wikimind.cli import app as root_app
from wikimind.integrity.costs import MIRROR_ENV_VAR
from wikimind.llm import CostMeter, FakeLLM
from wikimind.prices import EMBED_MODEL
from wikimind.qa import cli as qa_cli
from wikimind.qa.chat import ChatCitation, ChatTurnResult
from wikimind.qa.prompts import CALL_SITE_EMBED, claim_ref

runner = CliRunner(env={"COLUMNS": "200"})

Q1 = "What architecture does the Transformer use?"
Q2_FOLLOWUP = "What are its limitations?"
CLAIM_TEXT = "The Transformer uses attention."


class _FixedEmbedder:
    model = EMBED_MODEL

    def __init__(self, meter: CostMeter | None = None) -> None:
        self.meter = meter

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self.meter is not None:
            self.meter.record(
                call_site=CALL_SITE_EMBED, model=EMBED_MODEL, in_tokens=len(texts), out_tokens=0
            )
        return [basis_vector(0) for _ in texts]


def _seed_case(conn, project_name: str):
    """One project, one claim, one concept seed; returns (project_id, claim_id, slug)."""

    project_id = conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id", (project_name,)
    ).fetchone()[0]
    sha = uuid4().hex
    doc_id = conn.execute(
        "INSERT INTO documents (project_id, sha256, source_uri, parser, prompt_version, "
        "model, schema_version) VALUES (%s, %s, %s, 'text', 'compile-v0', 'fake-llm', 'v1') "
        "RETURNING id",
        (project_id, sha, "file:///papers/attn-crm6-fixture.pdf"),
    ).fetchone()[0]
    citation = seed_node(conn, project_id, f"source:{sha}", node_type="citation")
    cversion = seed_node_version(conn, project_id, citation, CLAIM_TEXT)
    seed_embedding(conn, project_id, cversion, EMBED_MODEL, basis_vector(100))
    concept = seed_node(conn, project_id, f"attn-crm6-{sha[:8]}", node_type="concept")
    nversion = seed_node_version(conn, project_id, concept, "Transformer attention architecture")
    seed_embedding(conn, project_id, nversion, EMBED_MODEL, basis_vector(0))
    edge = seed_edge(conn, project_id, concept, citation)
    channel_id = f"crm6-{uuid4().hex}"
    conn.execute(
        "INSERT INTO channels (id, project_id, document_id, kind, ordinal, raw_text) "
        "VALUES (%s, %s, %s, 'title', 0, %s)",
        (channel_id, project_id, doc_id, CLAIM_TEXT),
    )
    claim_id = conn.execute(
        "INSERT INTO claims (project_id, citation_node_id, channel_id, document_id, "
        "anchor_quote, anchor_span, text) VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, %s) "
        "RETURNING id",
        (project_id, citation, channel_id, doc_id, CLAIM_TEXT, CLAIM_TEXT),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO edge_sources (project_id, edge_id, claim_id) VALUES (%s, %s, %s)",
        (project_id, edge, claim_id),
    )
    return project_id, claim_id, "attn-crm6-fixture"


def _compose_payload(claim_id, slug: str) -> dict:
    ref = claim_ref(claim_id)
    return {
        "grounded": f"The Transformer uses attention [{ref}].",
        "general": "",
        "sufficient": True,
        "citations": [{"claim_id": ref, "document_slug": slug}],
    }


def _install_shared_fakes(monkeypatch, responses: list) -> FakeLLM:
    """One FakeLLM queue shared across CLI invocations; meter re-bound per call."""

    llm = FakeLLM(responses)

    def make_drafter(*, meter=None, **_kwargs):
        llm.meter = meter
        return llm

    embedder = _FixedEmbedder()

    def make_embedder(*, meter=None, **_kwargs):
        embedder.meter = meter
        return embedder

    monkeypatch.setattr(qa_cli, "GeminiClient", make_drafter)
    monkeypatch.setattr(qa_cli, "SentenceTransformerEmbedder", make_embedder)
    monkeypatch.delenv(MIRROR_ENV_VAR, raising=False)
    return llm


def _project_name() -> str:
    return f"crm6-{uuid4().hex[:8]}"


def _conversation_id_from_stderr(result) -> UUID:
    first_line = result.stderr.splitlines()[0]
    assert first_line.startswith("conversation: ")
    return UUID(first_line.removeprefix("conversation: ").strip())


def _message_count(db_conn, conversation_id: UUID) -> int:
    return db_conn.execute(
        "SELECT count(*) FROM messages WHERE conversation_id = %s", (conversation_id,)
    ).fetchone()[0]


# --- pure unit tests: loop, titles, renderers ----------------------------------


def _fake_result(conversation_id: UUID, answer: str) -> ChatTurnResult:
    now = datetime.now(UTC)
    user = Message(
        id=uuid4(),
        project_id=uuid4(),
        conversation_id=conversation_id,
        seq=1,
        role="user",
        content="q",
        turn_kind="standalone",
        standalone_question="q",
        tier=None,
        sufficient=None,
        citations=(),
        created_at=now,
    )
    assistant = Message(
        id=uuid4(),
        project_id=uuid4(),
        conversation_id=conversation_id,
        seq=2,
        role="assistant",
        content=answer,
        turn_kind="standalone",
        standalone_question="q",
        tier="A",
        sufficient=True,
        citations=(),
        created_at=now,
    )
    return ChatTurnResult(
        conversation_id=conversation_id,
        user_message=user,
        assistant_message=assistant,
        answer=answer,
        standalone_question="q",
        tier="A",
        tier_label="Grounded",
        sufficient=True,
        citations=(),
        unverified_removed=0,
        clarifying=False,
        shadow_cost_usd=0.0,
        ledger_events=0,
    )


def test_chat_loop_commands_and_eof(capsys) -> None:
    cid1, cid2 = uuid4(), uuid4()
    lines = iter(["hello", "", "/list", "/new", "world", f"/open {cid1}", "/bogus", "again"])
    turns: list[tuple[UUID, str]] = []

    def run_turn(cid, text):
        turns.append((cid, text))
        return _fake_result(cid, f"answer to {text}")

    rendered: list[str] = []
    opened = qa_cli._chat_loop(
        cid1,
        read_line=lambda: next(lines, None),
        run_turn=run_turn,
        render_turn=lambda r: rendered.append(r.answer),
        make_new=lambda: cid2,
        list_lines=lambda: ["<uuid>  <ts>  <title>"],
        open_conversation=lambda target: target,
    )
    assert opened == cid1  # /open switched back; EOF ends the loop cleanly
    assert turns == [(cid1, "hello"), (cid2, "world"), (cid1, "again")]
    assert rendered == ["answer to hello", "answer to world", "answer to again"]
    err = capsys.readouterr().err
    assert f"conversation: {cid1}" in err
    assert f"conversation: {cid2}" in err
    assert "you> " in err
    assert "unknown command" in err


def test_chat_loop_failed_turn_continues(capsys) -> None:
    cid = uuid4()
    lines = iter(["boom question", "fine question"])

    def run_turn(_cid, text):
        if text.startswith("boom"):
            raise RuntimeError("upstream exploded")
        return _fake_result(cid, "ok")

    rendered: list[str] = []
    qa_cli._chat_loop(
        cid,
        read_line=lambda: next(lines, None),
        run_turn=run_turn,
        render_turn=lambda r: rendered.append(r.answer),
        make_new=lambda: uuid4(),
        list_lines=list,
        open_conversation=lambda target: target,
    )
    assert rendered == ["ok"]
    assert "error: upstream exploded" in capsys.readouterr().err


def test_chat_loop_failing_commands_survive_and_quit(capsys) -> None:
    cid = uuid4()
    lines = iter(["/new", "/list", f"/open {uuid4()}", "/open", "hello", "/quit", "ignored"])

    def boom() -> None:
        raise RuntimeError("command backend down")

    def open_boom(_target):
        raise ConversationNotFoundError("conversation not found: x")

    turns: list[str] = []
    qa_cli._chat_loop(
        cid,
        read_line=lambda: next(lines, None),
        run_turn=lambda _cid, text: turns.append(text) or _fake_result(cid, "ok"),
        render_turn=lambda _r: None,
        make_new=boom,
        list_lines=boom,
        open_conversation=open_boom,
    )
    assert turns == ["hello"]  # /quit ended the loop; later lines never read as turns
    err = capsys.readouterr().err
    assert "command backend down" in err
    assert "conversation not found" in err
    assert "usage: /open <uuid>" in err


def test_display_title_algorithm() -> None:
    now = datetime.now(UTC)

    def conv(title: str) -> Conversation:
        return Conversation(
            id=uuid4(),
            project_id=uuid4(),
            title=title,
            status="active",
            summary=None,
            summary_through_seq=0,
            brief=ConversationBrief(),
            created_at=now,
            updated_at=now,
        )

    assert qa_cli._display_title(conv("  My   Title  "), "ignored") == "My Title"
    assert qa_cli._display_title(conv(""), "  first   user  msg ") == "first user msg"
    long = conv("x" * 90)
    assert qa_cli._display_title(long, None) == "x" * 80 + "…"
    empty = conv("   ")
    assert qa_cli._display_title(empty, "  ") == str(empty.id)[:8]
    assert qa_cli._display_title(empty, None) == str(empty.id)[:8]


def test_print_chat_turn_and_wire_shape(capsys) -> None:
    claim_id = uuid4()
    now = datetime(2026, 12, 8, 10, 30, 0, tzinfo=UTC)
    project_id, conversation_id = uuid4(), uuid4()
    user = Message(
        id=uuid4(),
        project_id=project_id,
        conversation_id=conversation_id,
        seq=1,
        role="user",
        content=Q1,
        turn_kind="standalone",
        standalone_question=Q1,
        tier=None,
        sufficient=None,
        citations=(),
        created_at=now,
    )
    assistant = Message(
        id=uuid4(),
        project_id=project_id,
        conversation_id=conversation_id,
        seq=2,
        role="assistant",
        content="The Transformer uses attention [c-1].",
        turn_kind="standalone",
        standalone_question=Q1,
        tier="A",
        sufficient=True,
        citations=(StoredCitation(claim_id=str(claim_id), document_slug="attn"),),
        created_at=now,
    )
    result = ChatTurnResult(
        conversation_id=conversation_id,
        user_message=user,
        assistant_message=assistant,
        answer="The Transformer uses attention [c-1].",
        standalone_question=Q1,
        tier="A",
        tier_label="Grounded",
        sufficient=True,
        citations=(
            ChatCitation(
                claim_id=str(claim_id), ref="c-1", document_slug="attn", node_status="active"
            ),
        ),
        unverified_removed=0,
        clarifying=False,
        shadow_cost_usd=0.000012,
        ledger_events=2,
    )
    qa_cli._print_chat_turn(result, {str(claim_id): CLAIM_TEXT})
    out = capsys.readouterr().out
    assert out.splitlines() == [
        "answer:   The Transformer uses attention [c-1].",
        "sufficient: true",
        "tier:     A — Grounded",
        "citations:",
        f"  [c-1] attn — {CLAIM_TEXT}",
        "shadow:   $0.000012000000 (2 ledger events)",
    ]

    wire = qa_cli._chat_turn_wire(result)
    assert set(wire) == {
        "conversation_id",
        "user_message",
        "assistant_message",
        "answer",
        "standalone_question",
        "tier",
        "tier_label",
        "sufficient",
        "citations",
        "unverified_removed",
        "clarifying",
        "shadow_cost_usd",
        "ledger_events",
    }
    assert wire["citations"] == [{"claim_id": str(claim_id), "document_slug": "attn"}]
    assert set(wire["assistant_message"]) == {
        "id",
        "project_id",
        "conversation_id",
        "seq",
        "role",
        "content",
        "turn_kind",
        "standalone_question",
        "tier",
        "sufficient",
        "citations",
        "created_at",
    }
    assert wire["assistant_message"]["citations"] == [
        {"claim_id": str(claim_id), "document_slug": "attn"}
    ]
    assert wire["user_message"]["created_at"] == "2026-12-08T10:30:00Z"
    assert set(wire["user_message"]) == set(wire["assistant_message"])
    assert wire["conversation_id"] == str(conversation_id)


def test_usage_errors_exit2_without_db(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WIKIMIND_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("WIKIMIND_DB", raising=False)

    both = runner.invoke(
        root_app,
        [
            "ask",
            Q1,
            "--conversation",
            str(uuid4()),
            "--new-conversation",
            "--dsn",
            "postgresql://x",
        ],
    )
    assert both.exit_code == 2
    assert both.stdout == ""  # usage errors never emit a stdout payload
    assert "mutually exclusive" in (both.stderr or both.output)

    malformed = runner.invoke(
        root_app, ["ask", Q1, "--conversation", "not-a-uuid", "--dsn", "postgresql://x"]
    )
    assert malformed.exit_code == 2
    assert malformed.stdout == ""
    assert "invalid conversation id" in (malformed.stderr or malformed.output)

    overlong = runner.invoke(
        root_app, ["ask", "x" * 4001, "--new-conversation", "--dsn", "postgresql://x"]
    )
    assert overlong.exit_code == 2
    assert overlong.stdout == ""

    chat_json = runner.invoke(root_app, ["chat", "--json", "--dsn", "postgresql://x"])
    assert chat_json.exit_code == 2

    show_bad = runner.invoke(root_app, ["conversations", "show", "nope", "--dsn", "postgresql://x"])
    assert show_bad.exit_code == 2


def test_help_surfaces() -> None:
    root = runner.invoke(root_app, ["--help"])
    assert root.exit_code == 0
    # Typer wraps at COLUMNS=200 in the module runner; check both words survive.
    assert "conversations" in root.output
    assert "chat" in root.output
    conv = runner.invoke(root_app, ["conversations", "--help"])
    assert conv.exit_code == 0
    assert "list" in conv.output and "show" in conv.output
    chat_help = runner.invoke(root_app, ["chat", "--help"])
    assert chat_help.exit_code == 0
    # Rich wraps long option names at narrow terminal widths (CI), splitting
    # e.g. "--conversation" across lines; compare whitespace/ANSI-free text.
    squashed_chat = re.sub(r"\s+", "", re.sub(r"\x1b\[[0-9;]*m", "", chat_help.output))
    assert "--conversation" in squashed_chat
    ask_help = runner.invoke(root_app, ["ask", "--help"])
    squashed_ask = re.sub(r"\s+", "", re.sub(r"\x1b\[[0-9;]*m", "", ask_help.output))
    assert "--new-conversation" in squashed_ask


# --- DB integration (Ruling 23): real Typer entry, template DB, fake models ---


def test_new_conversation_followup_show_and_list(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    rewrite = {
        "standalone_question": "What are the limitations of the Transformer architecture?",
        "ambiguous": False,
        "clarifying_question": None,
    }
    llm = _install_shared_fakes(
        monkeypatch, [_compose_payload(claim_id, slug), rewrite, _compose_payload(claim_id, slug)]
    )
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    first = runner.invoke(root_app, ["ask", Q1, "--new-conversation", *base])
    assert first.exit_code == 0, first.output
    conversation_id = _conversation_id_from_stderr(first)
    assert first.stdout.startswith("answer:   The Transformer uses attention")
    assert "sufficient: true" in first.stdout
    assert "tier:     A — Grounded" in first.stdout
    assert f"[{claim_ref(claim_id)}] {slug} — {CLAIM_TEXT}" in first.stdout
    assert "you>" not in first.stdout

    second = runner.invoke(
        root_app, ["ask", Q2_FOLLOWUP, "--conversation", str(conversation_id), *base]
    )
    assert second.exit_code == 0, second.output
    # The follow-up rewrite saw the first turn (history-aware, §b.4).
    rewrite_calls = [c for c in llm.calls if c.call_site == "qa.rewrite"]
    assert len(rewrite_calls) == 1
    assert Q1 in rewrite_calls[0].user
    assert "The Transformer uses attention" in rewrite_calls[0].user

    assert _message_count(db_conn, conversation_id) == 4

    show = runner.invoke(root_app, ["conversations", "show", str(conversation_id), *base])
    assert show.exit_code == 0, show.output
    lines = show.stdout.splitlines()
    assert lines[0] == f"[1 user] {Q1}"
    assert lines[1].startswith("[2 assistant (tier: A — Grounded)] The Transformer uses attention")
    assert lines[2] == f"[3 user] {Q2_FOLLOWUP}"
    assert lines[3].startswith("[4 assistant (tier: A — Grounded)]")

    listing = runner.invoke(root_app, ["conversations", "list", *base])
    assert listing.exit_code == 0, listing.output
    matching = [ln for ln in listing.stdout.splitlines() if str(conversation_id) in ln]
    assert len(matching) == 1
    assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", matching[0])
    assert matching[0].endswith(Q1)  # display title falls back to first user message

    # Unknown conversation: not-found is exit 2 (both ask and show).
    unknown = runner.invoke(root_app, ["ask", Q1, "--conversation", str(uuid4()), *base])
    assert unknown.exit_code == 2
    unknown_show = runner.invoke(root_app, ["conversations", "show", str(uuid4()), *base])
    assert unknown_show.exit_code == 2
    unknown_chat = runner.invoke(
        root_app, ["chat", "--conversation", str(uuid4()), *base], input=""
    )
    assert unknown_chat.exit_code == 2

    # Cross-project ids behave as not-found (§0.4 guard 2), exit 2.
    other = _project_name()
    db_conn.execute("INSERT INTO projects (name) VALUES (%s)", (other,))
    db_conn.commit()
    cross = runner.invoke(
        root_app,
        [
            "ask",
            Q1,
            "--conversation",
            str(conversation_id),
            "--project",
            other,
            "--dsn",
            test_dsn,
            "--costs-path",
            costs,
        ],
    )
    assert cross.exit_code == 2
    assert cross.stdout == ""


def test_conversation_json_one_line_wire(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    _install_shared_fakes(
        monkeypatch, [_compose_payload(claim_id, slug), _compose_payload(claim_id, slug)]
    )
    costs = str(tmp_path / "costs.jsonl")

    result = runner.invoke(
        root_app,
        [
            "ask",
            Q1,
            "--new-conversation",
            "--json",
            "--project",
            name,
            "--dsn",
            test_dsn,
            "--costs-path",
            costs,
        ],
    )
    assert result.exit_code == 0, result.output
    # stdout is exactly one line of JSON; the banner stays on stderr.
    assert result.stdout.count("\n") == 1
    payload = json.loads(result.stdout)
    assert set(payload) == {
        "conversation_id",
        "user_message",
        "assistant_message",
        "answer",
        "standalone_question",
        "tier",
        "tier_label",
        "sufficient",
        "citations",
        "unverified_removed",
        "clarifying",
        "shadow_cost_usd",
        "ledger_events",
    }
    assert payload["conversation_id"] == str(_conversation_id_from_stderr(result))
    assert payload["tier"] == "A" and payload["tier_label"] == "Grounded"
    assert payload["sufficient"] is True and payload["clarifying"] is False
    assert payload["citations"] == [{"claim_id": str(claim_id), "document_slug": slug}]
    assistant = payload["assistant_message"]
    assert assistant["tier"] == "A" and assistant["sufficient"] is True
    assert assistant["created_at"].endswith("Z")
    assert payload["user_message"]["seq"] == 1 and assistant["seq"] == 2

    # Existing-conversation --json: same wire shape, seqs continue, no banner.
    again = runner.invoke(
        root_app,
        [
            "ask",
            Q1,
            "--conversation",
            payload["conversation_id"],
            "--json",
            "--project",
            name,
            "--dsn",
            test_dsn,
            "--costs-path",
            costs,
        ],
    )
    assert again.exit_code == 0, again.output
    assert again.stderr == ""
    second = json.loads(again.stdout)
    assert second["conversation_id"] == payload["conversation_id"]
    assert second["user_message"]["seq"] == 3 and second["assistant_message"]["seq"] == 4


def test_repl_two_turns_eof_persists_four(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    rewrite = {
        "standalone_question": "What are the limitations of the Transformer architecture?",
        "ambiguous": False,
        "clarifying_question": None,
    }
    llm = _install_shared_fakes(
        monkeypatch, [_compose_payload(claim_id, slug), rewrite, _compose_payload(claim_id, slug)]
    )
    costs = str(tmp_path / "costs.jsonl")

    result = runner.invoke(
        root_app,
        ["chat", "--project", name, "--dsn", test_dsn, "--costs-path", costs],
        input=f"{Q1}\n{Q2_FOLLOWUP}\n",
    )
    assert result.exit_code == 0, result.output
    assert result.stdout.count("answer:   ") == 2
    assert "you>" not in result.stdout  # prompts are stderr-only (stdout discipline)
    assert "conversation: " in result.stderr
    assert "you> " in result.stderr
    conversation_id = _conversation_id_from_stderr(result)
    assert _message_count(db_conn, conversation_id) == 4
    rewrite_calls = [c for c in llm.calls if c.call_site == "qa.rewrite"]
    assert len(rewrite_calls) == 1 and Q1 in rewrite_calls[0].user


def test_repl_ambiguous_followup_is_clarify_turn(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    rewrite = {
        "standalone_question": "What about it?",
        "ambiguous": True,
        "clarifying_question": "Which topic do you mean by it?",
    }
    _install_shared_fakes(monkeypatch, [_compose_payload(claim_id, slug), rewrite])
    costs = str(tmp_path / "costs.jsonl")

    result = runner.invoke(
        root_app,
        ["chat", "--project", name, "--dsn", test_dsn, "--costs-path", costs],
        input=f"{Q1}\nWhat about it?\n/exit\n",
    )
    assert result.exit_code == 0, result.output
    assert "tier:     clarify — Needs clarification" in result.stdout
    assert "answer:   Which topic do you mean by it?" in result.stdout
    assert "  (none)" in result.stdout
    conversation_id = _conversation_id_from_stderr(result)
    assert _message_count(db_conn, conversation_id) == 4
    tier = db_conn.execute(
        "SELECT tier FROM messages WHERE conversation_id = %s AND seq = 4",
        (conversation_id,),
    ).fetchone()[0]
    assert tier == "clarify"


def test_repl_failed_turn_recovers_and_persists_nothing(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    q2 = "How does self-attention work in the Transformer architecture today?"
    q3 = "Which component uses soft alignment in the Transformer architecture?"
    _install_shared_fakes(
        monkeypatch,
        [
            _compose_payload(claim_id, slug),
            RuntimeError("upstream exploded"),
            _compose_payload(claim_id, slug),
        ],
    )
    costs = str(tmp_path / "costs.jsonl")

    result = runner.invoke(
        root_app,
        ["chat", "--project", name, "--dsn", test_dsn, "--costs-path", costs],
        input=f"{Q1}\n{q2}\n{q3}\n",
    )
    assert result.exit_code == 0, result.output
    assert result.stdout.count("answer:   ") == 2  # turns 1 and 3 only
    assert "error: upstream exploded" in result.stderr
    conversation_id = _conversation_id_from_stderr(result)
    contents = [
        row[0]
        for row in db_conn.execute(
            "SELECT content FROM messages WHERE conversation_id = %s ORDER BY seq",
            (conversation_id,),
        ).fetchall()
    ]
    assert len(contents) == 4  # failed turn persisted nothing (no half turn)
    assert q2 not in contents
    assert contents[2] == q3


def test_show_prints_summary_header_when_present(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    _install_shared_fakes(monkeypatch, [_compose_payload(claim_id, slug)])
    costs = str(tmp_path / "costs.jsonl")

    asked = runner.invoke(
        root_app,
        [
            "ask",
            Q1,
            "--new-conversation",
            "--project",
            name,
            "--dsn",
            test_dsn,
            "--costs-path",
            costs,
        ],
    )
    assert asked.exit_code == 0, asked.output
    conversation_id = _conversation_id_from_stderr(asked)
    db_conn.execute(
        "UPDATE conversations SET summary = %s, summary_through_seq = 2 WHERE id = %s",
        ("The user asked about the Transformer architecture.", conversation_id),
    )
    db_conn.commit()

    show = runner.invoke(
        root_app,
        [
            "conversations",
            "show",
            str(conversation_id),
            "--project",
            name,
            "--dsn",
            test_dsn,
            "--costs-path",
            costs,
        ],
    )
    assert show.exit_code == 0, show.output
    assert show.stdout.splitlines()[0] == (
        "summary: The user asked about the Transformer architecture."
    )


def test_archived_conversation_fails_before_llm_spend(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    llm = _install_shared_fakes(monkeypatch, [_compose_payload(claim_id, slug)])
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    asked = runner.invoke(root_app, ["ask", Q1, "--new-conversation", *base])
    assert asked.exit_code == 0, asked.output
    conversation_id = _conversation_id_from_stderr(asked)
    db_conn.execute(
        "UPDATE conversations SET status = 'archived' WHERE id = %s", (conversation_id,)
    )
    db_conn.commit()

    calls_before = len(llm.calls)
    refused = runner.invoke(root_app, ["ask", Q1, "--conversation", str(conversation_id), *base])
    assert refused.exit_code == 2
    assert refused.stdout == ""
    refused_chat = runner.invoke(
        root_app, ["chat", "--conversation", str(conversation_id), *base], input=""
    )
    assert refused_chat.exit_code == 2
    assert len(llm.calls) == calls_before  # no metered spend on a usage error

    # Reads still work for archived conversations (transcript remains showable).
    show = runner.invoke(root_app, ["conversations", "show", str(conversation_id), *base])
    assert show.exit_code == 0, show.output
    assert show.stdout.splitlines()[0] == f"[1 user] {Q1}"


def test_chat_continues_existing_conversation(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    _pid, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    rewrite = {
        "standalone_question": "What are the limitations of the Transformer architecture?",
        "ambiguous": False,
        "clarifying_question": None,
    }
    _install_shared_fakes(
        monkeypatch, [_compose_payload(claim_id, slug), rewrite, _compose_payload(claim_id, slug)]
    )
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    asked = runner.invoke(root_app, ["ask", Q1, "--new-conversation", *base])
    assert asked.exit_code == 0, asked.output
    conversation_id = _conversation_id_from_stderr(asked)

    result = runner.invoke(
        root_app,
        ["chat", "--conversation", str(conversation_id), *base],
        input=f"{Q2_FOLLOWUP}\n",
    )
    assert result.exit_code == 0, result.output
    assert result.stdout.count("answer:   ") == 1
    assert _conversation_id_from_stderr(result) == conversation_id
    assert _message_count(db_conn, conversation_id) == 4


def test_new_conversation_failure_leaves_empty_listed_row(db_conn, test_dsn, monkeypatch, tmp_path):
    # Pinned decision: create precedes the turn, so an upstream failure exits 1
    # with an empty (but listed, short-id-titled) conversation — mirroring the
    # HTTP POST /conversations create-first shape. No turn rows are persisted.
    name = _project_name()
    _pid, _claim_id, _slug = _seed_case(db_conn, name)
    db_conn.commit()
    _install_shared_fakes(monkeypatch, [RuntimeError("upstream exploded")])
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    failed = runner.invoke(root_app, ["ask", Q1, "--new-conversation", *base])
    assert failed.exit_code == 1
    assert failed.stdout == ""
    conversation_id = _conversation_id_from_stderr(failed)
    assert _message_count(db_conn, conversation_id) == 0

    listing = runner.invoke(root_app, ["conversations", "list", *base])
    assert listing.exit_code == 0, listing.output
    matching = [ln for ln in listing.stdout.splitlines() if str(conversation_id) in ln]
    assert len(matching) == 1
    assert matching[0].endswith(str(conversation_id)[:8])


# --- P11: proposal review surface (conversations proposals ...) ----------------


SUMMARY = "Rolling summary: the Transformer uses attention."


def _seed_turns(test_dsn, project_id: UUID, count: int) -> Conversation:
    """Create one conversation with ``count`` persisted turns (dict_row shape)."""

    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as chat_conn:
        store = SqlConversationStore(chat_conn)
        conversation = store.create_conversation(project_id)
        for n in range(1, count + 1):
            store.append_turn(
                project_id,
                conversation.id,
                user_content=f"question {n}?",
                turn_kind="standalone",
                assistant_content=f"answer {n}",
                standalone_question=f"question {n}?",
                tier="A",
                sufficient=True,
            )
    return conversation


def _proposal_rows(test_dsn, proposal_id: UUID):
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as conn:
        return conn.execute(
            "SELECT status, applied_node_id FROM chat_proposals WHERE id = %s",
            (proposal_id,),
        ).fetchone()


def test_proposals_apply_summary_end_to_end(db_conn, test_dsn, monkeypatch, tmp_path):
    name = _project_name()
    project_id, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    # 19 stored turns + the CLI turn below = the 20-turn G1 trigger in answer_turn.
    conversation = _seed_turns(test_dsn, UUID(str(project_id)), 19)
    llm = _install_shared_fakes(
        monkeypatch, [_compose_payload(claim_id, slug), {"summary": SUMMARY}]
    )
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    turn = runner.invoke(root_app, ["ask", Q1, "--conversation", str(conversation.id), *base])
    assert turn.exit_code == 0, turn.output
    assert [call.call_site for call in llm.calls].count("qa.summarise") == 1

    listing = runner.invoke(
        root_app,
        ["conversations", "proposals", "list", str(conversation.id), *base],
    )
    assert listing.exit_code == 0, listing.output
    lines = listing.stdout.splitlines()
    assert len(lines) == 1
    assert "summary" in lines[0] and "pending" in lines[0] and "through seq 40" in lines[0]
    proposal_id = UUID(lines[0].split()[0])

    shown = runner.invoke(
        root_app,
        ["conversations", "proposals", "show", str(proposal_id), "--json", *base],
    )
    assert shown.exit_code == 0, shown.output
    wire = json.loads(shown.stdout)
    assert wire["id"] == str(proposal_id)
    assert wire["kind"] == "summary" and wire["status"] == "pending"
    assert wire["payload"]["summary_through_seq"] == 40
    assert wire["payload"]["summary"] == SUMMARY
    assert wire["applied_node_id"] is None

    applied = runner.invoke(
        root_app,
        ["conversations", "proposals", "apply", str(proposal_id), *base],
    )
    assert applied.exit_code == 0, applied.output
    assert f"applied: {proposal_id}" in applied.stdout
    assert "summary_through_seq: 40" in applied.stdout
    assert f"summary: {SUMMARY}" in applied.stdout

    row = _proposal_rows(test_dsn, proposal_id)
    assert row["status"] == "applied" and row["applied_node_id"] is not None

    transcript = runner.invoke(root_app, ["conversations", "show", str(conversation.id), *base])
    assert transcript.exit_code == 0, transcript.output
    assert transcript.stdout.splitlines()[0] == f"summary: {SUMMARY}"

    # Context now loads the summary instead of the 40 raw messages.
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as chat_conn:
        context = SqlConversationStore(chat_conn).load_context(
            UUID(str(project_id)), conversation.id
        )
    assert context.summary == SUMMARY
    assert context.messages == ()

    # Applying twice is refused without minting anything twice.
    again = runner.invoke(
        root_app,
        ["conversations", "proposals", "apply", str(proposal_id), *base],
    )
    assert again.exit_code == 2

    unknown = runner.invoke(root_app, ["conversations", "proposals", "apply", str(uuid4()), *base])
    assert unknown.exit_code == 2


def test_proposals_list_all_show_and_reject(db_conn, test_dsn, tmp_path):
    name = _project_name()
    project_id, _claim_id, _slug = _seed_case(db_conn, name)
    db_conn.commit()
    conversation = _seed_turns(test_dsn, UUID(str(project_id)), 1)
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as chat_conn:
        proposal = SqlConversationStore(chat_conn).create_proposal(
            UUID(str(project_id)),
            conversation.id,
            kind="summary",
            payload={"summary": "s", "summary_through_seq": 2, "memory_node_id": None},
        )
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    listed = runner.invoke(
        root_app,
        ["conversations", "proposals", "list", str(conversation.id), "--json", *base],
    )
    assert listed.exit_code == 0, listed.output
    assert json.loads(listed.stdout)["proposals"][0]["id"] == str(proposal.id)

    rejected = runner.invoke(
        root_app,
        [
            "conversations",
            "proposals",
            "reject",
            str(proposal.id),
            "--reason",
            "not now",
            *base,
        ],
    )
    assert rejected.exit_code == 0, rejected.output
    assert f"rejected: {proposal.id}" in rejected.stdout
    assert "reason: not now" in rejected.stdout
    assert _proposal_rows(test_dsn, proposal.id)["status"] == "rejected"

    # Default listing hides it; --all shows it.
    pending = runner.invoke(
        root_app, ["conversations", "proposals", "list", str(conversation.id), *base]
    )
    assert pending.exit_code == 0 and pending.stdout == ""
    every = runner.invoke(
        root_app,
        ["conversations", "proposals", "list", str(conversation.id), "--all", *base],
    )
    assert every.exit_code == 0
    assert "rejected" in every.stdout

    shown = runner.invoke(root_app, ["conversations", "proposals", "show", str(proposal.id), *base])
    assert shown.exit_code == 0
    assert "status:        rejected" in shown.stdout


def test_proposals_apply_g2_forged_payload_refused(db_conn, test_dsn, tmp_path):
    """The citation gate is re-derived from stored messages at CLI apply time."""

    name = _project_name()
    project_id, claim_id, _slug = _seed_case(db_conn, name)
    db_conn.commit()
    conversation = _seed_turns(test_dsn, UUID(str(project_id)), 1)
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as chat_conn:
        proposal = SqlConversationStore(chat_conn).create_proposal(
            UUID(str(project_id)),
            conversation.id,
            kind="synthesis",
            payload={
                "title": "Forged synthesis",
                # In-project claim that this conversation never cited.
                "claim_ids": [str(claim_id)],
                "document_slugs": ["attn-crm6-fixture"],
            },
        )
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    result = runner.invoke(
        root_app, ["conversations", "proposals", "apply", str(proposal.id), *base]
    )

    assert result.exit_code == 2
    assert "not a verified citation" in result.output
    row = _proposal_rows(test_dsn, proposal.id)
    assert row["status"] == "pending" and row["applied_node_id"] is None
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as conn:
        count = conn.execute(
            "SELECT count(*) AS n FROM nodes WHERE project_id = %s AND node_type = 'synthetic'",
            (UUID(str(project_id)),),
        ).fetchone()["n"]
    assert count == 0


def test_proposals_apply_synthesis_end_to_end(db_conn, test_dsn, tmp_path):
    """The positive G2 apply branch: synthetic node + ledger + version."""

    name = _project_name()
    project_id, claim_id, slug = _seed_case(db_conn, name)
    db_conn.commit()
    pid = UUID(str(project_id))
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as chat_conn:
        store = SqlConversationStore(chat_conn)
        conversation = store.create_conversation(pid)
        store.append_turn(
            pid,
            conversation.id,
            user_content="what is known?",
            turn_kind="standalone",
            assistant_content="Attention is used.",
            standalone_question="what is known?",
            tier="A",
            sufficient=True,
            citations=(StoredCitation(claim_id=str(claim_id), document_slug=slug),),
        )
        proposal = propose_synthesis(store, pid, conversation.id, title="Findings")
    costs = str(tmp_path / "costs.jsonl")
    base = ["--project", name, "--dsn", test_dsn, "--costs-path", costs]

    applied = runner.invoke(
        root_app, ["conversations", "proposals", "apply", str(proposal.id), *base]
    )

    assert applied.exit_code == 0, applied.output
    assert f"applied: {proposal.id}" in applied.stdout
    assert "kind:    synthesis" in applied.stdout
    assert "title:   Findings" in applied.stdout
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as conn:
        row = conn.execute(
            "SELECT status, applied_node_id FROM chat_proposals WHERE id = %s",
            (proposal.id,),
        ).fetchone()
        assert row["status"] == "applied"
        node_id = row["applied_node_id"]
        blocks = conn.execute(
            "SELECT count(*) AS n FROM ledger_blocks WHERE node_id = %s", (node_id,)
        ).fetchone()["n"]
        assert blocks == 1
        version = conn.execute(
            "SELECT rendered_text FROM node_versions WHERE node_id = %s AND version = 1",
            (node_id,),
        ).fetchone()
    assert version["rendered_text"].startswith("Findings\n\n- The Transformer uses attention.")
    assert f"({slug})" in version["rendered_text"]
