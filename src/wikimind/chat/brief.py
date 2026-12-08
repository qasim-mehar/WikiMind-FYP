"""Living conversation brief (CRM-1 contract §f.4).

The brief is derived, replaceable state stored on the conversation row
(``conversations.brief`` JSONB, written through the store's ``update_brief``
inside the writer lock).  It is recomputed deterministically — no LLM —
from the stored messages plus any ``contradicts`` edges between the claims
the conversation cited, and it is append-only per field: entries already in
the stored brief are never dropped or reordered, new entries are appended
in first-seen order.  A contradiction between turns therefore appears under
``contradictions`` instead of overwriting an earlier finding.

``ConversationBrief`` itself is defined in :mod:`wikimind.chat.store`
(P1, contract §b.2) and re-exported here; this module owns the update logic.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg

from wikimind.chat.errors import ChatStoreError, ConversationNotFoundError
from wikimind.chat.store import (
    Conversation,
    ConversationBrief,
    ConversationStore,
    Message,
)
from wikimind.db.locks import with_writer_lock

__all__ = ["ConversationBrief", "build_brief", "update_brief"]

# Assistant tiers that count as grounded findings / retrieval turns (§f.4).
_GROUNDED_TIERS = ("A", "B")
_RETRIEVAL_TIERS = ("A", "B", "C")


def _append_new(existing: Sequence[str], additions: Sequence[str]) -> tuple[str, ...]:
    """``existing`` plus the additions not already present, order preserved."""

    result = list(existing)
    seen = set(result)
    for item in additions:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return tuple(result)


def _latest_question(messages: Sequence[Message], fallback: str) -> str:
    """Latest assistant message's standalone question (or its raw user text)."""

    assistant_index = -1
    for index, message in enumerate(messages):
        if message.role == "assistant":
            assistant_index = index
    if assistant_index < 0:
        return fallback
    latest = messages[assistant_index]
    if latest.standalone_question and latest.standalone_question.strip():
        return latest.standalone_question
    for message in reversed(messages[:assistant_index]):
        if message.role == "user":
            return message.content
    return fallback


def build_brief(
    messages: Sequence[Message],
    existing: ConversationBrief | None = None,
    *,
    contradiction_entries: Sequence[str] = (),
) -> ConversationBrief:
    """Recompute the brief from stored ``messages`` (pure, deterministic).

    Per §f.4: ``question`` is the latest assistant message's
    ``standalone_question`` (or raw user text); ``findings`` gains the
    verbatim assistant content of tier A/B turns; ``gaps`` gains the
    standalone question of every insufficient retrieval turn (tiers A/B/C
    with ``sufficient is False`` — meta/clarify turns never gap);
    ``sources`` gains verified citations' document slugs in first-seen
    order; ``contradictions`` gains the caller-supplied entries (see
    :func:`update_brief` for the graph-backed ones).  Every field is
    append-only relative to ``existing`` and deduped.
    """

    base = existing if existing is not None else ConversationBrief()
    findings: tuple[str, ...] = base.findings
    gaps: tuple[str, ...] = base.gaps
    sources: tuple[str, ...] = base.sources

    new_findings: list[str] = []
    new_gaps: list[str] = []
    new_sources: list[str] = []
    for message in messages:
        if message.role != "assistant":
            continue
        if message.tier in _GROUNDED_TIERS:
            new_findings.append(message.content)
        if (
            message.sufficient is False
            and message.tier in _RETRIEVAL_TIERS
            and message.standalone_question
            and message.standalone_question.strip()
        ):
            new_gaps.append(message.standalone_question)
        for citation in message.citations:
            new_sources.append(citation.document_slug)

    return ConversationBrief(
        question=_latest_question(messages, base.question),
        findings=_append_new(findings, new_findings),
        contradictions=_append_new(base.contradictions, contradiction_entries),
        gaps=_append_new(gaps, new_gaps),
        sources=_append_new(sources, new_sources),
    )


def _field(row: Any, name: str, index: int) -> Any:
    """Read one column under either row factory (render.versions pattern)."""

    return row[name] if isinstance(row, dict) else row[index]


def _contradiction_entries(
    conn: psycopg.Connection, project_id: UUID, messages: Sequence[Message]
) -> tuple[str, ...]:
    """``"<slugA> contradicts <slugB>"`` for cited claim pairs joined by an edge.

    A pair counts when both claims were cited in this conversation, they are
    both recorded in one ``contradicts`` edge's ``edge_sources`` (the graph
    provenance the compile lane writes), and the first claim's citation node
    is the edge's source while the second's is its target — mirroring how
    compile mints a contradicts edge (new claim's document node ->
    contradicted claim's document node).  Entries are emitted in
    first-cited order and deduped.  Project-scoped read; no writes.
    """

    slug_by_claim: dict[str, str] = {}
    cited_order: list[str] = []
    for message in messages:
        if message.role != "assistant":
            continue
        for citation in message.citations:
            try:
                claim_key = str(UUID(str(citation.claim_id)))
            except (ValueError, TypeError, AttributeError):
                continue
            if claim_key not in slug_by_claim:
                slug_by_claim[claim_key] = citation.document_slug
                cited_order.append(claim_key)
    if len(cited_order) < 2:
        return ()

    cited_ids = [UUID(key) for key in cited_order]
    rows = conn.execute(
        "SELECT id, citation_node_id FROM claims WHERE project_id = %s AND id = ANY(%s)",
        (project_id, cited_ids),
    ).fetchall()
    node_by_claim = {
        str(UUID(str(_field(row, "id", 0)))): str(UUID(str(_field(row, "citation_node_id", 1))))
        for row in rows
    }
    if len(node_by_claim) < 2:
        return ()

    edge_rows = conn.execute(
        """
        SELECT e.src_node, e.dst_node, es.claim_id
        FROM edges e
        JOIN edge_sources es ON es.edge_id = e.id AND es.project_id = e.project_id
        WHERE e.project_id = %s AND e.edge_type = 'contradicts'
          AND EXISTS (
              SELECT 1 FROM edge_sources cited
              WHERE cited.edge_id = e.id AND cited.project_id = e.project_id
                AND cited.claim_id = ANY(%s)
          )
        """,
        (project_id, cited_ids),
    ).fetchall()
    edge_claims: dict[tuple[str, str], set[str]] = {}
    for row in edge_rows:
        key = (
            str(UUID(str(_field(row, "src_node", 0)))),
            str(UUID(str(_field(row, "dst_node", 1)))),
        )
        claim_key = str(UUID(str(_field(row, "claim_id", 2))))
        if claim_key in node_by_claim:
            edge_claims.setdefault(key, set()).add(claim_key)

    entries: list[str] = []
    seen: set[str] = set()
    for first in cited_order:
        first_node = node_by_claim.get(first)
        if first_node is None:
            continue
        for second in cited_order:
            if second == first:
                continue
            second_node = node_by_claim.get(second)
            if second_node is None:
                continue
            claims_on_edge = edge_claims.get((first_node, second_node))
            if claims_on_edge and first in claims_on_edge and second in claims_on_edge:
                entry = f"{slug_by_claim[first]} contradicts {slug_by_claim[second]}"
                if entry not in seen:
                    seen.add(entry)
                    entries.append(entry)
    return tuple(entries)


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


def _resolve_conn(store: ConversationStore, conn: psycopg.Connection | None) -> Any | None:
    """Explicit ``conn`` wins; else the SQL store's shared connection (§b.3).

    The frozen store protocol has no graph-read method, so contradiction
    detection needs the same dict_row/autocommit connection the store was
    built on.  With neither, detection is skipped and previously recorded
    entries are preserved (append-only), never lost.
    """

    if conn is not None:
        return conn
    return getattr(store, "_conn", None)


def _update_brief_inner(
    store: ConversationStore,
    project_id: UUID,
    conversation_id: UUID,
    conn: Any | None,
) -> Conversation:
    conversation = store.get_conversation(project_id, conversation_id)
    if conversation is None or conversation.status != "active":
        raise ConversationNotFoundError(
            f"conversation {conversation_id} not found in project {project_id}"
        )
    messages = _list_all_messages(store, project_id, conversation_id)

    entries: tuple[str, ...] = ()
    if conn is not None:
        try:
            entries = _contradiction_entries(conn, project_id, messages)
        except psycopg.Error as exc:
            raise ChatStoreError(f"could not read contradiction edges: {exc}") from exc

    brief = build_brief(messages, conversation.brief, contradiction_entries=entries)
    return store.update_brief(project_id, conversation_id, brief)


def update_brief(
    store: ConversationStore,
    project_id: UUID,
    conversation_id: UUID,
    *,
    conn: psycopg.Connection | None = None,
) -> Conversation:
    """Recompute and persist the living brief for one conversation (§f.4).

    Called best-effort by ``answer_turn`` after each turn and callable
    explicitly.  Reads the whole conversation through the store protocol,
    derives contradiction entries from the project graph when a connection
    is available (explicit ``conn`` or the SQL store's own), and persists
    via the store's ``update_brief`` (writer lock + ``brief_updated``
    event).  When a connection is available the whole read-modify-write
    runs inside one writer-lock transaction (the store's own lock nests
    as a savepoint), so a concurrent turn cannot interleave an older
    snapshot over a newer brief.  Archived conversations raise
    ``ConversationNotFoundError`` per the §b.3 archived matrix.
    """

    resolved = _resolve_conn(store, conn)
    if resolved is not None:
        with with_writer_lock(project_id, conn=resolved):
            return _update_brief_inner(store, project_id, conversation_id, resolved)
    return _update_brief_inner(store, project_id, conversation_id, None)
