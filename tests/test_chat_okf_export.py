"""CRM-1 P7: OKF brief export (contract §f.4 G3) — DB-free fake store.

The conformance test parses the emitted bundle the way an outside consumer
would: a minimal YAML-subset frontmatter parser (the exporter emits JSON
scalars/collections, which are valid YAML), OKF v0.2 SPEC §8/§9
reserved-file structure, §11 required frontmatter, timestamp and actor
formats, ``sources`` shape, and link resolution.  Signals only: no
confidence float, no ``verified`` key.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

import pytest

from wikimind.chat.errors import ChatStoreError, ConversationNotFoundError
from wikimind.chat.okf_export import (
    OKF_SPEC_COMMIT,
    OKF_SPEC_VERSION,
    display_title,
    export_brief,
)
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


def _msg(seq: int, role: str, content: str, *, tier=None, citations=(), created_at=CREATED_AT):  # type: ignore[no-untyped-def]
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
        created_at=created_at,
    )


def _conversation(*, title="My Research", status="active", brief=None, updated_at=CREATED_AT):  # type: ignore[no-untyped-def]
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
        updated_at=updated_at,
    )


class FakeStore:
    """Minimal protocol fake: export reads get_conversation + list_messages."""

    def __init__(self, conversation, messages, *, page_cap=None):  # type: ignore[no-untyped-def]
        self._conversation = conversation
        self._messages = list(messages)
        self._page_cap = page_cap

    def get_conversation(self, project_id, conversation_id):  # type: ignore[no-untyped-def]
        if self._conversation is None:
            return None
        if project_id != PROJECT_ID or conversation_id != CONVERSATION_ID:
            return None
        return self._conversation

    def list_messages(self, project_id, conversation_id, *, after_seq=0, limit=200):  # type: ignore[no-untyped-def]
        cap = min(limit, self._page_cap) if self._page_cap else limit
        return [m for m in self._messages if m.seq > after_seq][:cap]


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


# ---------------------------------------------------------------------------
# Independent consumer-side parser + OKF v0.2 conformance checks
# ---------------------------------------------------------------------------


def _yaml_printable(char: str) -> bool:
    """YAML 1.2 c-printable minus ambiguous line separators (NEL, LS, PS)."""

    code = ord(char)
    if code in (0x85, 0x2028, 0x2029):
        return False
    return (
        code in (0x09, 0x0A, 0x0D)
        or 0x20 <= code <= 0x7E
        or 0xA0 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or 0x10000 <= code <= 0x10FFFF
    )


_FRONTMATTER_KEY = re.compile(r"^[a-z_][a-z0-9_]*$")


def _parse_document(text: str) -> tuple[dict | None, str]:
    """Minimal YAML-subset frontmatter parser (a consumer view).

    Deliberately knows nothing about the exporter's internals: a document is
    ``---`` frontmatter ``---`` body, each frontmatter line is
    ``key: <JSON value>`` (the exporter emits JSON scalars/collections, a
    subset of YAML), and the block must be a legal YAML character stream.
    A value that is not valid JSON is rejected rather than guessed at.
    """

    if not text.startswith("---\n"):
        return None, text
    end = text.index("\n---\n", 4)
    block = text[4:end]
    for char in block:
        assert _yaml_printable(char), f"character {char!r} is not allowed in YAML"
    data: dict = {}
    for line in block.splitlines():
        key, sep, raw = line.partition(": ")
        assert sep, f"malformed frontmatter line: {line!r}"
        assert _FRONTMATTER_KEY.match(key), f"malformed frontmatter key: {key!r}"
        assert key not in data, f"duplicate frontmatter key: {key!r}"
        data[key] = json.loads(raw)  # strict: JSON is the YAML subset we emit
    return data, text[end + 5 :]


_OFFSET_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$")
_ACTOR = re.compile(r"^(?:[^/\s]+/[^/\s]+|human:\S+|process:\S+)$")
_LINK = re.compile(r"\[(?:\\.|[^\]])*\]\(([^)]+)\)")
_DATE_HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2})$")

_RESERVED = {"index.md", "log.md"}


def _walk(value, path="frontmatter"):  # type: ignore[no-untyped-def]
    yield path, value
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk(item, f"{path}.{key}")
    elif isinstance(value, list):
        for position, item in enumerate(value):
            yield from _walk(item, f"{path}[{position}]")


def _assert_conformant_bundle(bundle: Path) -> None:
    """OKF v0.2 conformance (SPEC §11) plus the project's signal invariants."""

    paths = sorted(bundle.rglob("*.md"))
    assert paths, "empty bundle"
    assert (bundle / "index.md") in paths

    concept_paths = [path for path in paths if path.name not in _RESERVED]
    assert concept_paths

    for path in paths:
        text = path.read_text(encoding="utf-8")
        frontmatter, body = _parse_document(text)

        if path.name == "index.md":
            # SPEC §8/§12: no frontmatter except okf_version in the root.
            assert path.parent == bundle
            assert frontmatter is not None, "root index.md must declare okf_version"
            assert set(frontmatter) == {"okf_version"}
            assert frontmatter["okf_version"] == OKF_SPEC_VERSION
            assert isinstance(frontmatter["okf_version"], str)
            targets = _LINK.findall(body)
            assert targets, "index.md lists no concepts"
            for target in targets:
                assert target.startswith("/"), f"index link not bundle-absolute: {target}"
                assert (bundle / target.lstrip("/")).exists(), f"dangling index link: {target}"
            linked = {target.lstrip("/") for target in targets}
            for concept in concept_paths:
                assert concept.relative_to(bundle).as_posix() in linked, (
                    f"{concept.name} is missing from index.md"
                )
            continue

        if path.name == "log.md":
            # SPEC §9: no frontmatter; date-grouped entries, newest first.
            assert frontmatter is None, "log.md must not carry frontmatter"
            assert body.startswith("# "), "log.md needs a heading"
            days: list[date] = []
            for line in body.splitlines():
                match = _DATE_HEADING.match(line)
                if match:
                    days.append(date.fromisoformat(match.group(1)))
                elif line.startswith("* "):
                    assert days, "log entry before any date heading"
            assert days == sorted(days, reverse=True), "log dates are not newest-first"
            continue

        # Concept document: SPEC §4.1/§11.
        assert frontmatter is not None, f"{path.name}: missing frontmatter"
        assert isinstance(frontmatter.get("type"), str) and frontmatter["type"], (
            f"{path.name}: type must be a non-empty string"
        )

        for keypath, value in _walk(frontmatter):
            assert not isinstance(value, float), f"{path.name}: float at {keypath}"
            leaf = keypath.rsplit(".", 1)[-1].split("[")[0].lower()
            assert "verified" not in leaf, f"{path.name}: verified key at {keypath}"
            assert "confidence" not in leaf, f"{path.name}: confidence key at {keypath}"

        generated = frontmatter["generated"]
        assert set(generated) == {"by", "at"}
        assert _ACTOR.match(generated["by"]), generated["by"]
        assert _OFFSET_TIMESTAMP.match(generated["at"]), generated["at"]

        sources = frontmatter.get("sources")
        if sources is not None:
            assert isinstance(sources, list)
            ids = set()
            for entry in sources:
                assert isinstance(entry, dict)
                assert isinstance(entry.get("resource"), str) and entry["resource"]
                assert entry.get("id") not in ids
                ids.add(entry.get("id"))
                assert (bundle / entry["resource"].lstrip("/")).exists(), (
                    f"{path.name}: dangling source resource {entry['resource']}"
                )


# ---------------------------------------------------------------------------
# Export behaviour
# ---------------------------------------------------------------------------


def test_okf_pin_constants() -> None:
    assert OKF_SPEC_VERSION == "0.2"
    assert OKF_SPEC_COMMIT == "ad30107"


def test_export_bundle_structure_and_signals(tmp_path: Path) -> None:
    store = FakeStore(_conversation(), _messages())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "bundle")

    assert out == tmp_path / "bundle"
    assert sorted(p.name for p in out.iterdir()) == [
        "brief.md",
        "index.md",
        "log.md",
        "paper-a.md",
        "paper-b.md",
    ]

    index_data, index_body = _parse_document((out / "index.md").read_text(encoding="utf-8"))
    assert index_data == {"okf_version": "0.2"}
    assert "* [My Research](/brief.md)" in index_body
    assert "* [paper-a](/paper-a.md)" in index_body
    assert "* [paper-b](/paper-b.md)" in index_body

    brief_data, brief_body = _parse_document((out / "brief.md").read_text(encoding="utf-8"))
    assert brief_data["type"] == "conversation-brief"
    assert brief_data["title"] == "My Research"
    assert brief_data["description"]
    assert brief_data["generated"] == {
        "by": "wikimind-chat/none",
        "at": "2026-01-02T03:04:05Z",
    }
    assert brief_data["turn_count"] == 2
    assert brief_data["sources"] == [
        {"id": "paper-a", "resource": "/paper-a.md", "title": "paper-a"},
        {"id": "paper-b", "resource": "/paper-b.md", "title": "paper-b"},
    ]
    assert "## Question" in brief_body
    assert "What is X?" in brief_body
    assert "- X is a thing." in brief_body
    assert "- What are the limitations of X?" in brief_body

    source_data, source_body = _parse_document((out / "paper-a.md").read_text(encoding="utf-8"))
    assert source_data["type"] == "source-signal"
    assert source_data["title"] == "paper-a"
    assert source_data["description"]
    assert source_data["generated"] == brief_data["generated"]
    assert "- seq 2 assistant tier=A" in source_body

    uncited_data, uncited_body = _parse_document((out / "paper-b.md").read_text(encoding="utf-8"))
    assert uncited_data["title"] == "paper-b"
    assert "- (none)" in uncited_body

    assert (out / "log.md").read_text(encoding="utf-8") == (
        "# Update Log\n"
        "\n"
        "## 2026-01-02\n"
        "* seq 4 assistant tier=C\n"
        "* seq 3 user tier=-\n"
        "* seq 2 assistant tier=A\n"
        "* seq 1 user tier=-\n"
    )

    _assert_conformant_bundle(out)

    for path in out.iterdir():
        text = path.read_text(encoding="utf-8")
        assert "confidence" not in text.lower()
        assert '"verified"' not in text
        assert "verified:" not in text


def test_export_generated_by_names_model_when_supplied(tmp_path: Path) -> None:
    store = FakeStore(_conversation(), _messages())

    out = export_brief(
        store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path, model="gemini-3.1-flash-lite"
    )

    brief_data, _ = _parse_document((out / "brief.md").read_text(encoding="utf-8"))
    assert brief_data["generated"]["by"] == "wikimind-chat/gemini-3.1-flash-lite"
    source_data, _ = _parse_document((out / "paper-a.md").read_text(encoding="utf-8"))
    assert source_data["generated"]["by"] == "wikimind-chat/gemini-3.1-flash-lite"

    # A model name with whitespace still yields one §7 actor token.
    spaced = export_brief(
        store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "spaced", model=" gemini 3 flash\n"
    )
    spaced_data, _ = _parse_document((spaced / "brief.md").read_text(encoding="utf-8"))
    assert spaced_data["generated"]["by"] == "wikimind-chat/gemini-3-flash"

    # A provider-qualified id is flattened to a single-token version too.
    slashed = export_brief(
        store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "slashed", model="nvidia/nemotron-3"
    )
    slashed_data, _ = _parse_document((slashed / "brief.md").read_text(encoding="utf-8"))
    assert slashed_data["generated"]["by"] == "wikimind-chat/nvidia-nemotron-3"


def test_export_reserved_and_unsafe_source_slugs(tmp_path: Path) -> None:
    brief = ConversationBrief(sources=("index", "log", "a/b", "brief"))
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
        "brief-2.md",
        "brief.md",
        "index-source.md",
        "index.md",
        "log-source.md",
        "log.md",
    ]
    assert not (out / "a").exists()
    index_data, _ = _parse_document((out / "index.md").read_text(encoding="utf-8"))
    assert index_data == {"okf_version": "0.2"}
    brief_data, _ = _parse_document((out / "brief.md").read_text(encoding="utf-8"))
    assert brief_data["type"] == "conversation-brief"
    assert [entry["resource"] for entry in brief_data["sources"]] == [
        "/index-source.md",
        "/log-source.md",
        "/a-b.md",
        "/brief-2.md",
    ]
    assert (out / "log.md").read_text(encoding="utf-8").startswith("# Update Log")
    _assert_conformant_bundle(out)


def test_export_missing_conversation_and_archived_conversation(tmp_path: Path) -> None:
    with pytest.raises(ConversationNotFoundError):
        export_brief(FakeStore(None, ()), PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    store = FakeStore(_conversation(status="archived"), _messages())
    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "archived")
    assert (out / "index.md").exists()
    assert (out / "brief.md").exists()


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
    first_data, _ = _parse_document((out / "index-source.md").read_text(encoding="utf-8"))
    second_data, _ = _parse_document((out / "index-source-2.md").read_text(encoding="utf-8"))
    assert first_data["title"] == "index"
    assert second_data["title"] == "index-source"


def test_export_overlong_slug_refused_before_writing(tmp_path: Path) -> None:
    brief = ConversationBrief(sources=("x" * 300,))
    store = FakeStore(_conversation(brief=brief), _messages())

    with pytest.raises(ChatStoreError):
        export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()


def test_export_log_groups_dates_newest_first(tmp_path: Path) -> None:
    messages = (
        _msg(1, "user", "a", created_at=datetime(2026, 1, 2, 3, 0, tzinfo=UTC)),
        _msg(2, "assistant", "b", tier="B", created_at=datetime(2026, 1, 2, 4, 0, tzinfo=UTC)),
        _msg(3, "user", "c", created_at=datetime(2026, 2, 1, 5, 0, tzinfo=UTC)),
    )
    store = FakeStore(_conversation(), messages)

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    assert (out / "log.md").read_text(encoding="utf-8") == (
        "# Update Log\n"
        "\n"
        "## 2026-02-01\n"
        "* seq 3 user tier=-\n"
        "\n"
        "## 2026-01-02\n"
        "* seq 2 assistant tier=B\n"
        "* seq 1 user tier=-\n"
    )
    _assert_conformant_bundle(out)


def test_export_empty_brief_is_conformant(tmp_path: Path) -> None:
    store = FakeStore(_conversation(title="", brief=ConversationBrief()), ())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    assert sorted(p.name for p in out.iterdir()) == ["brief.md", "index.md", "log.md"]
    brief_data, _ = _parse_document((out / "brief.md").read_text(encoding="utf-8"))
    assert brief_data["sources"] == []
    assert brief_data["turn_count"] == 0
    assert brief_data["title"] == str(CONVERSATION_ID)[:8]
    assert (out / "log.md").read_text(encoding="utf-8") == "# Update Log\n"
    _assert_conformant_bundle(out)


def test_export_source_ids_stay_unique(tmp_path: Path) -> None:
    # A "a" duplicate colliding with a literal "a-2" slug must not reuse an id.
    brief = ConversationBrief(sources=("a", "a-2", "a"))
    store = FakeStore(_conversation(brief=brief), _messages())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    brief_data, _ = _parse_document((out / "brief.md").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in brief_data["sources"]] == ["a", "a-2", "a-3"]
    _assert_conformant_bundle(out)


def test_export_log_orders_by_timestamp_newest_first(tmp_path: Path) -> None:
    messages = (
        _msg(1, "user", "late", created_at=datetime(2026, 1, 2, 9, 0, tzinfo=UTC)),
        _msg(2, "assistant", "early", tier="B", created_at=datetime(2026, 1, 2, 8, 0, tzinfo=UTC)),
        # 2026-01-02T01:00+05:00 is 2026-01-01T20:00Z: grouped by the UTC date.
        _msg(
            3,
            "user",
            "offset",
            created_at=datetime.fromisoformat("2026-01-02T01:00:00+05:00"),
        ),
    )
    store = FakeStore(_conversation(), messages)

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    assert (out / "log.md").read_text(encoding="utf-8") == (
        "# Update Log\n"
        "\n"
        "## 2026-01-02\n"
        "* seq 1 user tier=-\n"
        "* seq 2 assistant tier=B\n"
        "\n"
        "## 2026-01-01\n"
        "* seq 3 user tier=-\n"
    )
    _assert_conformant_bundle(out)


def test_export_weird_slugs_and_giant_source_list_is_conformant(tmp_path: Path) -> None:
    weird = ("", "论文", "a[b]c", "a[b](c)", "line\nbreak", "x" * 200, "dup", "dup")
    many = tuple(f"paper-{position:03d}" for position in range(120))
    brief = ConversationBrief(sources=weird + many)
    messages = (
        _msg(
            1,
            "assistant",
            "answer",
            tier="A",
            citations=(
                StoredCitation(claim_id=CLAIM_A, document_slug="a[b]c"),
                StoredCitation(claim_id=CLAIM_A, document_slug="dup"),
            ),
        ),
    )
    store = FakeStore(_conversation(title="Weird [title] \\ sources", brief=brief), messages)

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    brief_data, _ = _parse_document((out / "brief.md").read_text(encoding="utf-8"))
    ids = [entry["id"] for entry in brief_data["sources"]]
    assert len(ids) == len(set(ids))
    assert ids[6] == "dup"
    assert ids[7] == "dup-2"
    resources = [entry["resource"] for entry in brief_data["sources"]]
    assert len(resources) == len(set(resources))
    _assert_conformant_bundle(out)


def test_export_escapes_yaml_illegal_characters(tmp_path: Path) -> None:
    # DEL, C1 controls and noncharacters are legal in Postgres text but not in
    # a YAML stream: they must be escaped, not written raw.
    weird = "del\x7f c1\x81 nel\x85 non\ufffe"
    brief = ConversationBrief(sources=(weird,))
    store = FakeStore(_conversation(brief=brief), ())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    source_data, _ = _parse_document((out / "del-c1-nel-non.md").read_text(encoding="utf-8"))
    assert source_data["title"] == weird
    _assert_conformant_bundle(out)


def test_export_pads_ancient_years(tmp_path: Path) -> None:
    ancient = datetime(1, 1, 1, tzinfo=UTC)
    store = FakeStore(
        _conversation(updated_at=ancient), (_msg(1, "user", "x", created_at=ancient),)
    )

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    brief_data, _ = _parse_document((out / "brief.md").read_text(encoding="utf-8"))
    assert brief_data["generated"]["at"] == "0001-01-01T00:00:00Z"
    assert (
        (out / "log.md").read_text(encoding="utf-8").startswith("# Update Log\n\n## 0001-01-01\n")
    )
    _assert_conformant_bundle(out)


def test_export_case_insensitive_and_windows_device_names(tmp_path: Path) -> None:
    brief = ConversationBrief(sources=("BRIEF", "A", "a", "CON", "NUL.", "com1"))
    store = FakeStore(_conversation(brief=brief), ())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    names = sorted(p.name for p in out.iterdir())
    assert "BRIEF-2.md" in names  # brief.md is taken case-insensitively
    assert "A.md" in names and "a-2.md" in names
    assert "CON-source.md" in names
    assert "NUL-source.md" in names
    assert "com1-source.md" in names
    _assert_conformant_bundle(out)


def test_export_pages_until_empty_even_on_short_pages(tmp_path: Path) -> None:
    messages = tuple(_msg(seq, "user", f"m{seq}") for seq in range(1, 301))
    store = FakeStore(_conversation(), messages, page_cap=100)

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    log = (out / "log.md").read_text(encoding="utf-8")
    assert sum(1 for line in log.splitlines() if line.startswith("* seq")) == 300


def test_export_refuses_a_store_that_never_advances(tmp_path: Path) -> None:
    class StuckStore(FakeStore):
        def list_messages(self, project_id, conversation_id, *, after_seq=0, limit=200):  # type: ignore[no-untyped-def]
            return [_msg(1, "user", "x")]

    with pytest.raises(ChatStoreError):
        export_brief(StuckStore(_conversation(), ()), PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_export_replaces_symlink_instead_of_following_it(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me", encoding="utf-8")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "paper-a.md").symlink_to(outside)
    store = FakeStore(_conversation(), _messages())

    export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=bundle)

    assert outside.read_text(encoding="utf-8") == "keep me"
    assert not (bundle / "paper-a.md").is_symlink()


def test_export_refuses_directory_target_before_writing(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    (bundle / "paper-b.md").mkdir(parents=True)
    store = FakeStore(_conversation(), _messages())

    with pytest.raises(ChatStoreError):
        export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=bundle)

    assert not (bundle / "paper-a.md").exists()
    assert not (bundle / "index.md").exists()


def test_export_accepts_a_255_byte_filename(tmp_path: Path) -> None:
    # The temporary name used for atomic writes must not depend on the
    # target name, or the 255-byte guard would pass and the write fail.
    long_slug = "x" * 252  # + ".md" == 255 bytes
    brief = ConversationBrief(sources=(long_slug,))
    store = FakeStore(_conversation(brief=brief), ())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    assert (out / f"{long_slug}.md").exists()
    _assert_conformant_bundle(out)


def test_export_out_dir_must_be_a_directory(tmp_path: Path) -> None:
    target = tmp_path / "bundle"
    target.write_text("not a directory", encoding="utf-8")
    store = FakeStore(_conversation(), _messages())

    with pytest.raises(ChatStoreError):
        export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=target)


def test_export_keeps_unrelated_files_and_drops_stale_index_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wikimind.chat import okf_export as okf

    out = tmp_path / "bundle"
    out.mkdir()
    (out / "keep.txt").write_text("keep", encoding="utf-8")
    (out / "index.md").write_text("stale", encoding="utf-8")
    store = FakeStore(_conversation(), _messages())

    original = okf._write_bundle_file

    def failing(path: Path, text: str) -> None:
        if path.name == "brief.md":
            raise ChatStoreError("boom")
        original(path, text)

    monkeypatch.setattr(okf, "_write_bundle_file", failing)

    with pytest.raises(ChatStoreError):
        export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=out)

    assert (out / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (out / "paper-a.md").exists()  # sources are written before the brief
    assert not (out / "index.md").exists()  # no stale completeness marker


def test_export_filename_traversal_is_contained(tmp_path: Path) -> None:
    slugs = ("..", "/etc/passwd", "a/../../b", "C:\\windows\\x", "../index")
    brief = ConversationBrief(sources=slugs)
    store = FakeStore(_conversation(brief=brief), ())

    out = export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path / "bundle")

    assert all(path.is_file() and path.parent == out for path in out.iterdir())
    assert not (tmp_path / "etc").exists()
    _assert_conformant_bundle(out)


def test_yaml_scalar_rejects_floats() -> None:
    from wikimind.chat.okf_export import _yaml_scalar

    with pytest.raises(TypeError):
        _yaml_scalar(0.9)


def test_export_lone_surrogate_in_body_fails_as_chat_store_error(tmp_path: Path) -> None:
    brief = ConversationBrief(findings=("bad \ud800",))
    store = FakeStore(_conversation(brief=brief), ())

    with pytest.raises(ChatStoreError):
        export_brief(store, PROJECT_ID, CONVERSATION_ID, out_dir=tmp_path)

    assert not (tmp_path / "index.md").exists()


def test_frontmatter_parser_rejects_invalid_yaml() -> None:
    with pytest.raises(json.JSONDecodeError):
        _parse_document("---\ntype: hello: world\n---\nbody")
    with pytest.raises(AssertionError):
        _parse_document('---\ntitle: "raw \x7f char"\n---\nbody')
    with pytest.raises(json.JSONDecodeError):
        _parse_document('---\ntype: ["unterminated"\n---\nbody')
