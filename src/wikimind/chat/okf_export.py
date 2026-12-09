"""G3 OKF brief export (CRM-1 contract §f.4) — the only OKF-aware module.

Exporting a conversation's living brief produces an OKF v0.2 bundle
directory.  The format is pinned at commit ``ad30107`` (``V0-NOTES.md``
O2); the bundle declares ``okf_version: "0.2"`` in its root ``index.md``
and the module carries the same pin in :data:`OKF_SPEC_VERSION` /
:data:`OKF_SPEC_COMMIT`.

Bundle layout (OKF v0.2 SPEC §3):

* ``index.md`` — the directory listing (reserved name, SPEC §8):
  frontmatter carries only ``okf_version`` and the body links every
  concept in the bundle with ``/``-rooted bundle-relative links;
* ``brief.md`` — the living brief as its own concept (``type:
  conversation-brief``): frontmatter ``{type, title, description,
  generated: {by, at}, turn_count, sources}`` plus the brief rendered as
  sections;
* one concept file per source in the brief (``type: source-signal``),
  named by a sanitized, collision-suffixed filename derived from the
  slug: frontmatter ``{type, title, description, generated}`` plus the
  citing turns;
* ``log.md`` — the update log (reserved name, SPEC §9): date-grouped
  entries, newest first, derived from message timestamps.

``generated.by`` follows OKF's actor convention (SPEC §7):
``wikimind-chat/<model>`` when the caller names the composing model, else
``wikimind-chat/none``; ``generated.at`` is the conversation's
``updated_at``.  Every timestamp is an ISO 8601 UTC datetime with an
explicit ``Z`` offset (SPEC §5).  ``sources`` is OKF-shaped (SPEC §5.1):
each entry is a mapping whose required ``resource`` is the bundle-relative
path of that source's signal concept.

Signals, not scores: the bundle records source lists, turn counts and
timestamps for a consumer to derive tiers from.  No confidence float is
ever emitted, and v1 never emits ``verified`` — the implemented schema has
no verified field to copy (contract §f.4 G3; adding one requires a
contract amendment).  Export is read-only: it writes only under
``out_dir``, never touches the database or the graph, and does not
recompute the brief.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from wikimind.chat.errors import ChatStoreError, ConversationNotFoundError
from wikimind.chat.store import Conversation, ConversationStore, Message

__all__ = [
    "OKF_SPEC_COMMIT",
    "OKF_SPEC_VERSION",
    "display_title",
    "export_brief",
]

# OKF v0.2 pinned at commit ad30107 (V0-NOTES.md O2: canonical repo
# GoogleCloudPlatform/open-knowledge-format, Apache-2.0).  A bump needs a new
# ruling naming its predecessor; bundles declare the version in root index.md.
OKF_SPEC_VERSION = "0.2"
OKF_SPEC_COMMIT = "ad30107"

_BRIEF_FILENAME = "brief.md"
_INDEX_FILENAME = "index.md"
_LOG_FILENAME = "log.md"

# Bundle-reserved file stems (OKF SPEC §3.1/§11 conformance): a source
# slugged "index" or "log" must never overwrite the bundle's own files.
_RESERVED_STEMS = frozenset({"index", "log"})

# Windows device names: a file whose stem is one of these cannot be created
# on Windows ("con.md" is still the CON device), so they are remapped too.
_WINDOWS_DEVICE_STEMS = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{number}" for number in range(1, 10)}
    | {f"lpt{number}" for number in range(1, 10)}
)

_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:  # e.g. datetime.max with a negative offset
        raise ChatStoreError("timestamp is outside the representable range") from exc


def _iso_z(value: datetime) -> str:
    """ISO8601 UTC with a ``Z`` suffix (``%Y-%m-%dT%H:%M:%SZ``).

    Fields are formatted explicitly: ``strftime`` does not zero-pad years
    below 1000, which would emit a non-ISO-8601 ``1-01-01T…``.
    """

    stamp = _utc(value)
    return (
        f"{stamp.year:04d}-{stamp.month:02d}-{stamp.day:02d}"
        f"T{stamp.hour:02d}:{stamp.minute:02d}:{stamp.second:02d}Z"
    )


def display_title(conversation: Conversation, messages: Sequence[Message]) -> str:
    """Frozen display-title algorithm (contract §d.2).

    The conversation title whitespace-collapsed if non-empty, else the
    first user message's content whitespace-collapsed; truncated to 80
    characters plus ``…`` if longer; empty falls back to the conversation
    short id.
    """

    title = " ".join((conversation.title or "").split())
    if not title:
        for message in messages:
            if message.role == "user":
                title = " ".join(message.content.split())
                break
    if len(title) > 80:
        title = title[:80] + "…"
    return title or str(conversation.id)[:8]


def _yaml_printable(char: str) -> bool:
    """Character safe to emit raw in a YAML scalar.

    YAML 1.2's ``c-printable`` minus NEL and the Unicode line/paragraph
    separators: YAML 1.1 consumers treat those as line breaks inside a
    scalar and silently fold them to spaces.
    """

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


def _yaml_escape(text: str) -> str:
    """Spell non-printable characters as YAML ``\\u``/``\\U`` escapes.

    ``json.dumps`` leaves DEL, most C1 controls, noncharacters and lone
    surrogates raw; YAML forbids them in a stream.  Inside the double-quoted
    scalars this module emits, ``\\uXXXX``/``\\UXXXXXXXX`` are valid YAML
    escapes that preserve the exact code point.
    """

    return "".join(
        char
        if _yaml_printable(char)
        else (f"\\u{ord(char):04x}" if ord(char) <= 0xFFFF else f"\\U{ord(char):08x}")
        for char in text
    )


def _yaml_scalar(value: object) -> str:
    """One YAML scalar/collection in flow style.

    Strings are emitted as JSON text, which is valid YAML double-quoted
    syntax; lists and mappings are emitted as JSON flow collections, which
    are valid YAML flow sequences/mappings (YAML 1.2 is a superset of
    JSON).  Ints stay bare — no float is ever passed here (signals, not
    scores).
    """

    if isinstance(value, bool):  # pragma: no cover - no bool fields are emitted
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # Signals, not scores: a float here would smuggle a confidence value
        # into the bundle, so it is a programming error, not data.
        raise TypeError("OKF frontmatter never carries floats (signals, not scores)")
    if isinstance(value, (dict, list, tuple)):
        return _yaml_escape(json.dumps(value, ensure_ascii=False))
    return _yaml_escape(json.dumps(str(value), ensure_ascii=False))


def _frontmatter(pairs: Sequence[tuple[str, object]]) -> str:
    lines = ["---"]
    lines.extend(f"{key}: {_yaml_scalar(value)}" for key, value in pairs)
    lines.append("---")
    return "\n".join(lines)


def _list_all_messages(
    store: ConversationStore, project_id: UUID, conversation_id: UUID
) -> list[Message]:
    """Every message in the conversation, paged through the store protocol.

    Stops only on an empty page: a store may return short pages before the
    conversation ends.  A page that does not advance ``seq`` would loop
    forever, so that is an error rather than a retry.
    """

    messages: list[Message] = []
    after_seq = 0
    while True:
        batch = store.list_messages(project_id, conversation_id, after_seq=after_seq, limit=1000)
        if not batch:
            return messages
        if batch[-1].seq <= after_seq:
            raise ChatStoreError(f"conversation store did not advance past seq {after_seq}")
        messages.extend(batch)
        after_seq = batch[-1].seq


def _source_filename(slug: str) -> str:
    """Flat bundle filename for one source slug (never a path traversal)."""

    stem = _UNSAFE_FILENAME_CHARS.sub("-", slug).strip("-.") or "source"
    if stem.lower() in _RESERVED_STEMS or stem.split(".")[0].lower() in _WINDOWS_DEVICE_STEMS:
        stem = f"{stem}-source"
    return f"{stem}.md"


def _unique_filenames(slugs: Sequence[str], *, taken: Sequence[str] = ()) -> list[str]:
    """Collision-free bundle filenames in brief order.

    ``taken`` seeds names that are already claimed (``brief.md``); distinct
    slugs can also flatten to the same filename (``a/b`` vs ``a-b``;
    ``index`` remaps onto ``index-source``).  Later collisions get a
    deterministic ``-2``, ``-3`` … suffix instead of silently overwriting
    the earlier file while the index still lists both.  Comparison is
    case-insensitive so the bundle stays safe on Windows/macOS
    filesystems, where ``A.md`` and ``a.md`` are one file.
    """

    used: set[str] = {name.casefold() for name in taken}
    names: list[str] = []
    for slug in slugs:
        name = _source_filename(slug)
        if name.casefold() in used:
            stem = name[: -len(".md")]
            suffix = 2
            while f"{stem}-{suffix}.md".casefold() in used:
                suffix += 1
            name = f"{stem}-{suffix}.md"
        used.add(name.casefold())
        names.append(name)
    return names


def _source_entries(slugs: Sequence[str], filenames: Sequence[str]) -> list[dict[str, str]]:
    """OKF ``sources`` entries (SPEC §5.1): ``{id, resource, title}``.

    ``resource`` is the bundle-relative path of the source's signal concept
    (a concrete artifact a consumer can follow); ``id`` is the wiki slug,
    kept unique even if a malformed brief repeats one (suffixes never steal
    an id that another raw slug owns); ``title`` is the raw slug for
    display.
    """

    reserved = {slug or "source" for slug in slugs}
    used: set[str] = set()
    entries: list[dict[str, str]] = []
    for slug, filename in zip(slugs, filenames, strict=True):
        base = slug or "source"
        entry_id = base
        suffix = 2
        while entry_id in used or (entry_id != base and entry_id in reserved):
            entry_id = f"{base}-{suffix}"
            suffix += 1
        used.add(entry_id)
        entries.append({"id": entry_id, "resource": f"/{filename}", "title": slug})
    return entries


def _brief_body(conversation: Conversation) -> str:
    brief = conversation.brief

    def bullets(items: Sequence[str]) -> str:
        return "\n".join(f"- {item}" for item in items) if items else "(none)"

    sections = [
        "## Question",
        brief.question if brief.question else "(none)",
        "## Findings",
        bullets(brief.findings),
        "## Contradictions",
        bullets(brief.contradictions),
        "## Gaps",
        bullets(brief.gaps),
        "## Sources",
        bullets(brief.sources),
    ]
    return "\n\n".join(sections)


def _citing_turns(messages: Sequence[Message]) -> dict[str, list[str]]:
    """Citing-turn lines per source slug, in one pass over the messages."""

    lines: dict[str, list[str]] = {}
    for message in messages:
        if message.role != "assistant":
            continue
        for slug in dict.fromkeys(citation.document_slug for citation in message.citations):
            lines.setdefault(slug, []).append(
                f"- seq {message.seq} assistant tier={message.tier or '-'}"
            )
    return lines


def _source_body(slug: str, citing_turns: dict[str, list[str]]) -> str:
    lines = citing_turns.get(slug, [])
    body = "\n".join(lines) if lines else "- (none)"
    return f"## Citing turns\n\n{body}"


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _brief_description(title: str) -> str:
    return f"Living research brief for the conversation {_one_line(title) or 'untitled'}."


def _source_description(slug: str) -> str:
    return f"Source signals for the document {_one_line(slug) or 'untitled'}."


def _md_escape(value: str) -> str:
    """Escape markdown link syntax (brackets/backslashes) in inline text."""

    return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _link_text(value: str) -> str:
    """Escape a value for use as markdown link text."""

    return _md_escape(_one_line(value) or "untitled")


def _index_body(concepts: Sequence[tuple[str, str, str]]) -> str:
    """OKF directory listing body (SPEC §8): one linked bullet per concept."""

    lines = ["# Concepts", ""]
    lines.extend(
        f"* [{_link_text(title)}](/{filename}) - {_md_escape(description)}"
        for title, filename, description in concepts
    )
    return "\n".join(lines)


def _log_body(messages: Sequence[Message]) -> str:
    """OKF update log (SPEC §9): date-grouped entries, newest first."""

    groups: dict[str, list[tuple[datetime, Message]]] = {}
    for message in messages:
        stamp = _utc(message.created_at)
        day = f"{stamp.year:04d}-{stamp.month:02d}-{stamp.day:02d}"
        groups.setdefault(day, []).append((stamp, message))
    lines = ["# Update Log"]
    for day in sorted(groups, reverse=True):
        lines.extend(["", f"## {day}"])
        newest_first = sorted(groups[day], key=lambda item: (item[0], item[1].seq), reverse=True)
        lines.extend(
            f"* seq {message.seq} {message.role} tier={message.tier or '-'}"
            for _stamp, message in newest_first
        )
    return "\n".join(lines) + "\n"


def _write_bundle_file(path: Path, text: str) -> None:
    """Atomically replace one managed bundle file.

    The temporary name is short and independent of ``path`` so a 255-byte
    target still fits the filesystem's name limit; ``os.replace`` swaps the
    directory entry itself, so a pre-existing symlink is replaced instead
    of followed (no write escapes ``out_dir``) and a failed write never
    truncates the previous good file.
    """

    if path.is_dir():
        raise ChatStoreError(f"cannot write OKF bundle file over directory: {path.name}")
    temporary = path.parent / f".okf-{uuid4().hex}.tmp"
    try:
        try:
            with open(temporary, "x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        except UnicodeEncodeError as exc:
            raise ChatStoreError(
                f"OKF bundle content for {path.name} is not encodable as UTF-8"
            ) from exc
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def export_brief(
    store: ConversationStore,
    project_id: UUID,
    conversation_id: UUID,
    *,
    out_dir: str | Path,
    model: str | None = None,
) -> Path:
    """Write the OKF brief bundle for one conversation under ``out_dir``.

    ``generated.by`` is ``wikimind-chat/<model>`` when the caller supplies
    the composing model, else ``wikimind-chat/none`` — the store keeps no
    per-turn model, so v1 callers that cannot name the compose model (the
    HTTP/CLI layers pass it when they have it) get the honest ``none``.
    The model is flattened to one actor token (SPEC §7).
    Returns the ``out_dir`` path.  Raises ``ConversationNotFoundError``
    for unknown/cross-project conversations and ``ChatStoreError`` when a
    source slug cannot be a bundle filename (over the 255-byte limit) or
    content is not encodable as UTF-8.  ``out_dir`` is the bundle
    directory: managed filenames are replaced atomically, a previous
    ``index.md`` is removed before writing and the new one is written last
    as the bundle-completeness marker (a failed export never leaves a
    stale marker), and unrelated pre-existing files are left untouched.
    """

    conversation = store.get_conversation(project_id, conversation_id)
    if conversation is None:
        raise ConversationNotFoundError(
            f"conversation {conversation_id} not found in project {project_id}"
        )
    messages = _list_all_messages(store, project_id, conversation_id)
    brief = conversation.brief

    filenames = _unique_filenames(brief.sources, taken=(_BRIEF_FILENAME,))
    for slug, filename in zip(brief.sources, filenames, strict=True):
        if len(filename.encode("utf-8")) > 255:
            raise ChatStoreError(
                f"source slug {slug!r} cannot be an OKF bundle filename (too long)"
            )

    model_name = (
        _UNSAFE_FILENAME_CHARS.sub("-", model).strip("-.") if isinstance(model, str) else ""
    )
    generated_by = f"wikimind-chat/{model_name}" if model_name else "wikimind-chat/none"
    generated = {"by": generated_by, "at": _iso_z(conversation.updated_at)}
    title = display_title(conversation, messages)
    turn_count = sum(1 for message in messages if message.role == "assistant")
    source_entries = _source_entries(brief.sources, filenames)
    citing_turns = _citing_turns(messages)

    out = Path(out_dir)
    if out.exists() and not out.is_dir():
        raise ChatStoreError(f"OKF bundle path is not a directory: {out.name}")
    out.mkdir(parents=True, exist_ok=True)
    for target in (
        *(out / name for name in filenames),
        out / _BRIEF_FILENAME,
        out / _LOG_FILENAME,
        out / _INDEX_FILENAME,
    ):
        if target.is_dir():
            raise ChatStoreError(f"cannot write OKF bundle file over directory: {target.name}")
    (out / _INDEX_FILENAME).unlink(missing_ok=True)

    for slug, filename in zip(brief.sources, filenames, strict=True):
        source_pairs: list[tuple[str, object]] = [
            ("type", "source-signal"),
            ("title", slug),
            ("description", _source_description(slug)),
            ("generated", generated),
        ]
        source_text = f"{_frontmatter(source_pairs)}\n\n{_source_body(slug, citing_turns)}\n"
        _write_bundle_file(out / filename, source_text)

    brief_pairs: list[tuple[str, object]] = [
        ("type", "conversation-brief"),
        ("title", title),
        ("description", _brief_description(title)),
        ("generated", generated),
        ("turn_count", turn_count),
        ("sources", source_entries),
    ]
    _write_bundle_file(
        out / _BRIEF_FILENAME,
        f"{_frontmatter(brief_pairs)}\n\n{_brief_body(conversation)}\n",
    )

    _write_bundle_file(out / _LOG_FILENAME, _log_body(messages))

    concepts = [(title, _BRIEF_FILENAME, _brief_description(title))]
    concepts.extend(
        (slug, filename, _source_description(slug))
        for slug, filename in zip(brief.sources, filenames, strict=True)
    )
    index_text = f"{_frontmatter([('okf_version', OKF_SPEC_VERSION)])}\n\n{_index_body(concepts)}\n"
    _write_bundle_file(out / _INDEX_FILENAME, index_text)

    return out
