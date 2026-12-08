"""G3 OKF brief export (CRM-1 contract §f.4) — the only OKF-aware module.

Exporting a conversation's living brief produces an OKF bundle directory:

* ``index.md`` — frontmatter ``{type: conversation-brief, title,
  generated_by, created_at, turn_count, sources}`` plus the brief rendered
  as sections;
* one ``<slug>.md`` per source in the brief — frontmatter
  ``{type: source-signal, title: <slug>, generated_by}`` plus the citing
  turns;
* ``log.md`` — one ``- seq {n} {role} tier={tier or -}`` line per message,
  oldest first (reserved bundle name, no frontmatter).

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
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from wikimind.chat.errors import ChatStoreError, ConversationNotFoundError
from wikimind.chat.store import Conversation, ConversationStore, Message

__all__ = ["display_title", "export_brief"]

# Bundle-reserved file stems (OKF SPEC §11 conformance): a source slugged
# "index" or "log" must never overwrite the bundle's own files.
_RESERVED_STEMS = frozenset({"index", "log"})

_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def _iso_z(value: datetime) -> str:
    """ISO8601 UTC with a ``Z`` suffix (``%Y-%m-%dT%H:%M:%SZ``)."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def _yaml_scalar(value: object) -> str:
    """One YAML scalar/sequence in flow style.

    Strings and string lists are emitted as JSON text, which is valid YAML
    double-quoted / flow-sequence syntax for the shapes this module emits;
    ints stay bare — no float is ever passed here (signals, not scores).
    """

    if isinstance(value, bool):  # pragma: no cover - no bool fields are emitted
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value), ensure_ascii=False)
    return json.dumps(str(value), ensure_ascii=False)


def _frontmatter(pairs: Sequence[tuple[str, object]]) -> str:
    lines = ["---"]
    lines.extend(f"{key}: {_yaml_scalar(value)}" for key, value in pairs)
    lines.append("---")
    return "\n".join(lines)


def _list_all_messages(
    store: ConversationStore, project_id: UUID, conversation_id: UUID
) -> list[Message]:
    """Every message in the conversation, paged through the store protocol."""

    messages: list[Message] = []
    after_seq = 0
    while True:
        batch = store.list_messages(project_id, conversation_id, after_seq=after_seq, limit=1000)
        messages.extend(batch)
        if len(batch) < 1000:
            return messages
        after_seq = batch[-1].seq


def _source_filename(slug: str) -> str:
    """Flat bundle filename for one source slug (never a path traversal)."""

    stem = _UNSAFE_FILENAME_CHARS.sub("-", slug).strip("-.") or "source"
    if stem.lower() in _RESERVED_STEMS:
        stem = f"{stem}-source"
    return f"{stem}.md"


def _unique_filenames(slugs: Sequence[str]) -> list[str]:
    """Collision-free bundle filenames in brief order.

    Distinct slugs can flatten to the same filename (``a/b`` vs ``a-b``;
    ``index`` remaps onto ``index-source``).  Later collisions get a
    deterministic ``-2``, ``-3`` … suffix instead of silently overwriting
    the earlier source file while ``index.md`` still lists both.
    """

    used: set[str] = set()
    names: list[str] = []
    for slug in slugs:
        name = _source_filename(slug)
        if name in used:
            stem = name[: -len(".md")]
            suffix = 2
            while f"{stem}-{suffix}.md" in used:
                suffix += 1
            name = f"{stem}-{suffix}.md"
        used.add(name)
        names.append(name)
    return names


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


def _source_body(slug: str, messages: Sequence[Message]) -> str:
    lines: list[str] = []
    for message in messages:
        if message.role != "assistant":
            continue
        if any(citation.document_slug == slug for citation in message.citations):
            lines.append(f"- seq {message.seq} assistant tier={message.tier or '-'}")
    body = "\n".join(lines) if lines else "- (none)"
    return f"## Citing turns\n\n{body}"


def export_brief(
    store: ConversationStore,
    project_id: UUID,
    conversation_id: UUID,
    *,
    out_dir: str | Path,
    model: str | None = None,
) -> Path:
    """Write the OKF brief bundle for one conversation under ``out_dir``.

    ``generated_by`` is ``wikimind-chat/<model>`` when the caller supplies
    the composing model, else ``wikimind-chat/none`` — the store keeps no
    per-turn model, so v1 callers that cannot name the compose model (the
    HTTP/CLI layers pass it when they have it) get the honest ``none``.
    Returns the ``out_dir`` path.  Raises ``ConversationNotFoundError``
    for unknown/cross-project conversations and ``ChatStoreError`` when a
    source slug cannot be a bundle filename (over the 255-byte limit) —
    validated before anything is written.  ``out_dir`` is the bundle
    directory: managed filenames are overwritten deterministically,
    ``index.md`` is written last as the bundle-completeness marker, and
    unrelated pre-existing files are left untouched.
    """

    conversation = store.get_conversation(project_id, conversation_id)
    if conversation is None:
        raise ConversationNotFoundError(
            f"conversation {conversation_id} not found in project {project_id}"
        )
    messages = _list_all_messages(store, project_id, conversation_id)
    brief = conversation.brief

    filenames = _unique_filenames(brief.sources)
    for slug, filename in zip(brief.sources, filenames, strict=True):
        if len(filename.encode("utf-8")) > 255:
            raise ChatStoreError(
                f"source slug {slug!r} cannot be an OKF bundle filename (too long)"
            )

    model_name = model.strip() if isinstance(model, str) else ""
    generated_by = f"wikimind-chat/{model_name}" if model_name else "wikimind-chat/none"
    turn_count = sum(1 for message in messages if message.role == "assistant")

    index_pairs: list[tuple[str, object]] = [
        ("type", "conversation-brief"),
        ("title", display_title(conversation, messages)),
        ("generated_by", generated_by),
        ("created_at", _iso_z(conversation.created_at)),
        ("turn_count", turn_count),
        ("sources", list(brief.sources)),
    ]
    index_text = f"{_frontmatter(index_pairs)}\n\n{_brief_body(conversation)}\n"

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    for slug, filename in zip(brief.sources, filenames, strict=True):
        source_pairs: list[tuple[str, object]] = [
            ("type", "source-signal"),
            ("title", slug),
            ("generated_by", generated_by),
        ]
        source_text = f"{_frontmatter(source_pairs)}\n\n{_source_body(slug, messages)}\n"
        (out / filename).write_text(source_text, encoding="utf-8")

    log_lines = [f"- seq {m.seq} {m.role} tier={m.tier or '-'}" for m in messages]
    (out / "log.md").write_text(
        ("\n".join(log_lines) + "\n") if log_lines else "", encoding="utf-8"
    )
    (out / "index.md").write_text(index_text, encoding="utf-8")

    return out
