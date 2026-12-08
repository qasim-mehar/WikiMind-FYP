"""CRM-1 P7: OKF brief export (contract §f.4 G3) — DB-free fake store.

Also mirrors the OKF §11 conformance shape the prompt pins: every
non-reserved bundle file carries a ``type``, reserved names are exactly
``index.md``/``log.md``, and unknown consumers can read the bundle
permissively.  Signals only: no confidence float, no ``verified`` key.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from wikimind.chat.errors import ConversationNotFoundError
from wikimind.chat.okf_export import display_title, export_brief
from wikimind.chat.store import (
    Conversation,
    ConversationBrief,
    Message,
    StoredCitation,
)

PROJECT_ID = UUID("11111111-1111-1111-1111-111111111111")
CONVERSATION_ID = UUID("22222222-2222-2222-2222-222222222222")
CREATED_AT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
CLAIM_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _msg(seq: int, role: str, content: str, *, tier=None, citations=()):  # type: ignore[no-untyped-def]
    return Message(
        id=uuid.uuid4(),
        project_id=PROJECT_ID,
        conversation_id=CONVERSATION_ID,
        seq=seq,
        role=role,
        content=content,
        turn_kind=None,
        standalone_question=None,
        tier=tier,
        sufficient=None,
        citations=citations,
        created_at=CREATED_AT,
    )


def _conversation(*, title="My Research", status="active", brief=None):  # type: ignore[no-untyped-def]
    return Conversation(
        id=CONVERSATION_ID,
        project_id=PROJECT_ID,
        title=title,
        status=status,
        summary=None,
        summary_through_seq=0,
        brief=brief
        or ConversationBrief(
            question="What is X?",
            findings=("X is a thing.",),
            contradictions=(),
            gaps=("What are the limitations of X?",),
            sources=("paper-a", "paper-b"),
        ),
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


class FakeStore:
    """Minimal protocol fake: export reads get_conversation + list_messages."""

    def __init__(self, conversation, messages):  # type: ignore[no-untyped-def]
        self._conversation = conversation
        self._messages = list(messages)

    def get_conversation(self, project_id, conversation_id):  # type: ignore[no-untyped-def]
        if self._conversation is None:
            return None
        if project_id != PROJECT_ID or conversation_id != CONVERSATION_ID:
            return None
        return self._conversation

    def list_messages(self, project_id, conversation_id, *, after_seq=0, limit=200):  # type: ignore[no-untyped-def]
        return [m for m in self._messages if m.seq > after_seq][:limit]


def _messages() -> tuple[Message, ...]:
    return (
        _msg(1, "user", "What is X?"),
        _msg(
            2,
            "assistant",
            "X is a thing.",
            tier="A",
            citations=(StoredCitation(claim_id=CLAIM_A, document_slug="paper-a"),),
        ),
        _msg(3, "user", "and its limitations?"),
        _msg(4, "assistant", "Generally speaking.", tier="C"),
    )


def _parse_frontmatter(text: str):  # type: ignore[no-untyped-def]
    assert text.startswith("---\n")
    end = text.index("\n---\n")
    data = {}
    for line in text[4:end].splitlines():
        key, _, raw = line.partition(": ")
        try:
            data[key] = json.loads(raw)
        except json.JSONDecodeError:
            data[key] = raw
    return data, text[end + 5 :]


def _assert_no_float_or_verified(value, path="frontmatter") -> None:  # type: ignore[no-untyped-def]
    assert not isinstance(value, float), f"float leaked at {path}"
    if isinstance(value, dict):
        for key, item in value.items():
            assert "verified" not in key.lower(), f"verified key at {path}.{key}"
            assert "confidence" not in key.lower(), f"confidence key at {path}.{key}"
            _assert_no_float_or_verified(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _assert_no_float_or_verified(item, f"{path}[{index}]")


def test_export_bundle_structure_and_signals(tmp_path: Path) -> None:
    store = FakeStore(_conversation(), _messages())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "bundle")

    assert out == tmp_path / "bundle"
    assert sorted(p.name for p in out.iterdir()) == [
        "index.md",
        "log.md",
        "paper-a.md",
        "paper-b.md",
    ]

    index_data, index_body = _parse_frontmatter((out / "index.md").read_text(encoding="utf-8"))
    assert index_data == {
        "type": "conversation-brief",
        "title": "My Research",
        "generated_by": "wikimind-chat/none",
        "created_at": "2026-01-02T03:04:05Z",
        "turn_count": 2,
        "sources": ["paper-a", "paper-b"],
    }
    assert "## Question" in index_body
    assert "What is X?" in index_body
    assert "- X is a thing." in index_body
    assert "- What are the limitations of X?" in index_body

    source_data, source_body = _parse_frontmatter((out / "paper-a.md").read_text(encoding="utf-8"))
    assert source_data == {
        "type": "source-signal",
        "title": "paper-a",
        "generated_by": "wikimind-chat/none",
    }
    assert "- seq 2 assistant tier=A" in source_body

    uncited_data, uncited_body = _parse_frontmatter(
        (out / "paper-b.md").read_text(encoding="utf-8")
    )
    assert uncited_data["title"] == "paper-b"
    assert "- (none)" in uncited_body

    assert (out / "log.md").read_text(encoding="utf-8") == (
        "- seq 1 user tier=-\n"
        "- seq 2 assistant tier=A\n"
        "- seq 3 user tier=-\n"
        "- seq 4 assistant tier=C\n"
    )

    for name in ("index.md", "paper-a.md", "paper-b.md"):
        text = (out / name).read_text(encoding="utf-8")
        data, _ = _parse_frontmatter(text)
        _assert_no_float_or_verified(data)
        assert "confidence" not in text.lower()
        assert '"verified"' not in text


def test_export_generated_by_names_model_when_supplied(tmp_path: Path) -> None:
    store = FakeStore(_conversation(), _messages())

    out = export_brief(
        store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path, model="gemini-3.1-flash-lite"
    )

    index_data, _ = _parse_frontmatter((out / "index.md").read_text(encoding="utf-8"))
    assert index_data["generated_by"] == "wikimind-chat/gemini-3.1-flash-lite"


def test_export_reserved_and_unsafe_source_slugs(tmp_path: Path) -> None:
    brief = ConversationBrief(sources=("index", "log", "a/b"))
    messages = (
        _msg(1, "user", "q?"),
        _msg(
            2,
            "assistant",
            "a",
            tier="A",
            citations=(
                StoredCitation(claim_id=CLAIM_A, document_slug="index"),
                StoredCitation(claim_id=CLAIM_A, document_slug="a/b"),
            ),
        ),
    )
    store = FakeStore(_conversation(brief=brief), messages)

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    assert sorted(p.name for p in out.iterdir()) == [
        "a-b.md",
        "index-source.md",
        "index.md",
        "log-source.md",
        "log.md",
    ]
    assert not (out / "a").exists()
    index_data, _ = _parse_frontmatter((out / "index.md").read_text(encoding="utf-8"))
    assert index_data["type"] == "conversation-brief"
    log_data_present = (out / "log.md").read_text(encoding="utf-8").startswith("- seq")
    assert log_data_present


def test_export_missing_conversation_and_archived_conversation(tmp_path: Path) -> None:
    with pytest.raises(ConversationNotFoundError):
        export_brief(FakeStore(None, ()), PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    store = FakeStore(_conversation(status="archived"), _messages())
    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "archived")
    assert (out / "index.md").exists()


def test_display_title_algorithm() -> None:
    messages = (_msg(1, "user", "  first   user\n question  "),)
    assert display_title(_conversation(title="  My   Research "), messages) == "My Research"
    assert display_title(_conversation(title=""), messages) == "first user question"

    long_title = "x" * 81
    assert display_title(_conversation(title=long_title), messages) == "x" * 80 + "…"

    no_user = (_msg(2, "assistant", "a"),)
    assert display_title(_conversation(title=""), no_user) == str(CONVERSATION_ID)[:8]


def test_export_filename_collisions_get_unique_names(tmp_path: Path) -> None:
    # "index" remaps to index-source.md; a literal "index-source" slug would
    # collide — the later file must get a suffix, not overwrite the first.
    brief = ConversationBrief(sources=("index", "index-source"))
    store = FakeStore(_conversation(brief=brief), _messages())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    assert (out / "index-source.md").exists()
    assert (out / "index-source-2.md").exists()
    first_data, _ = _parse_frontmatter((out / "index-source.md").read_text(encoding="utf-8"))
    second_data, _ = _parse_frontmatter((out / "index-source-2.md").read_text(encoding="utf-8"))
    assert first_data["title"] == "index"
    assert second_data["title"] == "index-source"


def test_export_overlong_slug_refused_before_writing(tmp_path: Path) -> None:
    from wikimind.chat.errors import ChatStoreError

    brief = ConversationBrief(sources=("x" * 300,))
    store = FakeStore(_conversation(brief=brief), _messages())

    with pytest.raises(ChatStoreError):
        export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()
