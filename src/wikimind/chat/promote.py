"""Gated crystallisation: G1 summary compaction + G2 file-to-synthesis (§f.4).

Proposals are inert rows (``chat_proposals``): creating one never holds the
writer lock across the review period (D9) — the summarise LLM call in
:func:`propose_summary` happens lock-free, and the store's brief creation
transaction is the only lock taken.  Applying a proposal is the single
writer-lock transaction that mints the node, writes its version-1
``node_versions`` row (append-only, Ruling 14), advances state, emits the
audit events, and marks the proposal applied — all atomically.

Version-1 rendering note: ``render.versions.materialize_version`` renders a
node from claims *connected by citation/edge provenance*, which cannot
represent G1 (a memory node whose page is the summary text) or G2 (payload
order, refs and slugs).  §f.4 therefore pins the version-1 text directly
(summary text for G1, :func:`render_synthesis_body` for G2); this module
writes that row inside the same lock discipline materialize_version
enforces (``writer_lock_held`` verified before minting).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from pydantic import ValidationError

from wikimind.chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    PromotionRefusedError,
    ProposalNotFoundError,
    SummaryWatermarkError,
)
from wikimind.chat.store import (
    SUMMARY_TRIGGER_TURNS,
    ChatProposal,
    ConversationStore,
    Message,
)
from wikimind.db.locks import with_writer_lock, writer_lock_held
from wikimind.integrity.events import (
    CONVERSATION_PROPOSAL_DECIDED,
    CONVERSATION_SUMMARY_UPDATED,
    MEMORY_COMPACTED,
    emit_event,
)
from wikimind.llm.cost import CostMeter
from wikimind.llm.errors import ResponseFormatError
from wikimind.llm.protocols import LLMClient
from wikimind.qa.pipeline import (
    EXCLUDED_NODE_STATUSES,
    QA_MAX_ATTEMPTS,
    VALIDATION_RETRIES,
    document_slug,
)
from wikimind.qa.prompts import (
    CALL_SITE_SUMMARISE,
    SUMMARISE_PROMPT,
    SUMMARISE_PROMPT_VERSION,
    SummaryPayload,
    build_summarise_user_message,
    claim_ref,
)

__all__ = [
    "MEMORY_COMPACTED",
    "SynthesisClaim",
    "apply_proposal",
    "decide_proposal",
    "propose_summary",
    "propose_synthesis",
    "render_synthesis_body",
]

_MAX_SYNTHESIS_CLAIMS = 50
# Automatic G1 regeneration after a rejection waits for a fresh trigger
# window (see _guard_rejected_summary); explicit requests bypass it.
REJECTED_SUMMARY_RETRY_TURNS = SUMMARY_TRIGGER_TURNS
_VALIDATION_NUDGE = (
    "\n\nYour previous response did not match the required JSON shape. "
    "Return only the required JSON object."
)

_PROPOSAL_COLUMNS = (
    "id, project_id, conversation_id, kind, status, payload, "
    "applied_node_id, created_at, decided_at"
)


# --- shared helpers -----------------------------------------------------------


def _field(row: Any, name: str, index: int) -> Any:
    """Read one column under either row factory (render.versions pattern)."""

    return row[name] if isinstance(row, dict) else row[index]


def _resolve_conn(store: ConversationStore, conn: psycopg.Connection | None) -> Any | None:
    """Explicit ``conn`` wins; else the SQL store's shared connection (§b.3)."""

    if conn is not None:
        return conn
    return getattr(store, "_conn", None)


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


def _require_conversation(store: ConversationStore, project_id: UUID, conversation_id: UUID):
    """The conversation, refusing missing/cross-project/archived parents.

    Proposal creation is a write, so the §b.3 archived-for-write matrix
    applies — checked here, before any metered LLM work is spent.
    """

    conversation = store.get_conversation(project_id, conversation_id)
    if conversation is None or conversation.status != "active":
        raise ConversationNotFoundError(
            f"conversation {conversation_id} not found in project {project_id}"
        )
    return conversation


def _memory_slug(proposal_id: UUID) -> str:
    return f"chat-memory-{proposal_id.hex[:12]}"


def _synthesis_slug(proposal_id: UUID) -> str:
    return f"chat-synthesis-{proposal_id.hex[:12]}"


def _insert_version1(
    conn: psycopg.Connection, project_id: UUID, node_id: UUID, rendered_text: str
) -> UUID:
    """Append the node's version-1 row and point ``current_version_id`` at it.

    The caller must already hold the project writer lock on ``conn``; this
    is verified (mirroring ``render.versions.materialize_version``) so a
    future refactor that drops the lock fails loudly instead of racing.
    """

    if not writer_lock_held(conn, project_id):
        raise ChatStoreError(
            f"version minting requires the project writer lock for {project_id}; "
            "wrap the call in wikimind.db.with_writer_lock"
        )
    row = conn.execute(
        "INSERT INTO node_versions (project_id, node_id, version, rendered_text) "
        "VALUES (%s, %s, 1, %s) RETURNING id",
        (project_id, node_id, rendered_text),
    ).fetchone()
    version_id = UUID(str(_field(row, "id", 0)))
    conn.execute(
        "UPDATE nodes SET current_version_id = %s WHERE id = %s AND project_id = %s",
        (version_id, node_id, project_id),
    )
    return version_id


def _mint_node(conn: psycopg.Connection, project_id: UUID, slug: str, node_type: str) -> UUID:
    row = conn.execute(
        "INSERT INTO nodes (project_id, slug, node_type) VALUES (%s, %s, %s) RETURNING id",
        (project_id, slug, node_type),
    ).fetchone()
    return UUID(str(_field(row, "id", 0)))


def _require_project_node(conn: psycopg.Connection, project_id: UUID, node_id: UUID) -> None:
    """Assert ``node_id`` exists in ``project_id`` before linking it.

    ``chat_proposals.applied_node_id`` carries no foreign key (migration 005;
    this lane may not add one), so the gated apply path verifies the link in
    code: the node is minted in the same transaction and must be visible under
    the same project scope.  The low-level ``store.decide_proposal`` API can
    still write an arbitrary id; no shipped surface calls it that way.
    """

    row = conn.execute(
        "SELECT 1 FROM nodes WHERE id = %s AND project_id = %s",
        (node_id, project_id),
    ).fetchone()
    if row is None:
        raise ChatStoreError(f"node {node_id} does not exist in project {project_id}")


def _complete_summary(drafter: LLMClient, user_message: str, *, max_retries: int) -> SummaryPayload:
    """One metered summarise call (+1 validation retry, the house pattern).

    Transport failures propagate as ``WikiMindLLMError`` (callers map them
    to an upstream error); a response that still does not validate after
    the retry raises ``ChatStoreError``.  Metering is recorded by the
    caller's metered drafter, exactly as in ``qa.chat.rewrite_followup``.
    """

    current = user_message
    last_error: ValidationError | ResponseFormatError | None = None
    for _ in range(VALIDATION_RETRIES + 1):
        try:
            result = drafter.complete(
                system=SUMMARISE_PROMPT,
                user=current,
                response_schema=SummaryPayload,
                call_site=CALL_SITE_SUMMARISE,
                max_retries=max_retries,
                meta={"arm": "chat", "prompt_version": SUMMARISE_PROMPT_VERSION},
            )
        except ResponseFormatError as exc:
            last_error = exc
            current = user_message + _VALIDATION_NUDGE
            continue
        try:
            return SummaryPayload.model_validate(result.json)
        except ValidationError as exc:
            last_error = exc
            current = user_message + _VALIDATION_NUDGE
    raise ChatStoreError(
        f"the drafter did not return a valid summary after one retry: {last_error}"
    )


# --- G1: summary proposal + apply ----------------------------------------------

_TURN_SEQ_RE = re.compile(r'<turn role="[^"]*" seq="(\d+)"')


def _summarise_coverage(unsummarised: Sequence[Message], summary: str | None) -> tuple[str, int]:
    """(user_message, through_seq): the largest oldest prefix the builder keeps whole.

    The §c.2 builder walks pairs newest→oldest and drops whatever does not
    fit ``CONTEXT_CHAR_BUDGET`` — newest-first retention.  Feeding it every
    unsummarised message and then advancing the watermark to the last
    assistant would silently skip the dropped *oldest* pairs forever (they
    fall behind the watermark without ever being summarised, violating the
    §f no-amnesia rule).  Instead, cover the oldest turns first: find the
    largest prefix (ending at an assistant message) whose every seq appears
    in the built block, summarise exactly that prefix, and let the next G1
    proposal cover the remainder.  In the common case (everything fits) the
    first probe already covers all unsummarised assistants.  Leading orphan
    assistants/system rows (manual appends only) are trimmed first, mirroring
    ``load_context``.  Raises ``PromotionRefusedError`` when even the first
    pair cannot fit whole — an honest refusal beats silent data loss.
    """

    first_user = next((i for i, m in enumerate(unsummarised) if m.role == "user"), None)
    work = list(unsummarised[first_user:]) if first_user is not None else []
    assistant_ends = [i for i, m in enumerate(work) if m.role == "assistant"]
    if not assistant_ends:
        raise PromotionRefusedError("no turns past the summary watermark to summarise (G1 refused)")

    for end in reversed(assistant_ends):
        prefix = work[: end + 1]
        user_message = build_summarise_user_message(summary=summary, messages=tuple(prefix))
        included = {int(seq) for seq in _TURN_SEQ_RE.findall(user_message)}
        if included >= {m.seq for m in prefix}:
            return user_message, work[end].seq
    raise PromotionRefusedError(
        "unsummarised history does not fit the summarise budget (G1 refused)"
    )


def _latest_kind_proposal(
    store: ConversationStore, project_id: UUID, conversation_id: UUID, kind: str
) -> ChatProposal | None:
    """The newest proposal of ``kind`` (explicit order, not list position)."""

    candidates = [
        proposal
        for proposal in store.list_proposals(project_id, conversation_id)
        if proposal.kind == kind
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda proposal: (proposal.created_at, str(proposal.id)))


def _guard_rejected_summary(
    store: ConversationStore,
    project_id: UUID,
    conversation_id: UUID,
    messages: Sequence[Message],
    *,
    regenerate: bool,
) -> None:
    """Cadence after a rejection: no automatic re-summarise on every turn.

    A rejected proposal leaves the watermark untouched, so the G1-due check in
    ``answer_turn`` stays true and would otherwise pay another ``qa.summarise``
    call on every following turn.  Automatic regeneration therefore waits for
    a fresh trigger window (``SUMMARY_TRIGGER_TURNS`` assistant messages past
    the rejected proposal's watermark); an explicit user request passes
    ``regenerate=True`` and is not throttled.
    """

    if regenerate:
        return
    latest = _latest_kind_proposal(store, project_id, conversation_id, "summary")
    if latest is None or latest.status != "rejected":
        return
    payload = latest.payload if isinstance(latest.payload, dict) else {}
    through_seq = payload.get("summary_through_seq")
    if isinstance(through_seq, bool) or not isinstance(through_seq, int):
        return
    new_turns = sum(1 for m in messages if m.seq > through_seq and m.role == "assistant")
    if new_turns >= REJECTED_SUMMARY_RETRY_TURNS:
        return
    raise PromotionRefusedError(
        "the last summary proposal was rejected; automatic regeneration waits for "
        f"{REJECTED_SUMMARY_RETRY_TURNS} new turns past seq {through_seq} "
        f"({new_turns} so far) or an explicit request (G1 refused)"
    )


def propose_summary(
    store: ConversationStore,
    project_id: UUID,
    conversation_id: UUID,
    *,
    drafter: LLMClient,
    meter: CostMeter,
    max_retries: int = QA_MAX_ATTEMPTS,
    regenerate: bool = False,
) -> ChatProposal:
    """Create a G1 summary proposal covering the oldest unsummarised turns.

    Refused (``PromotionRefusedError``) when there are 0 turns past the
    watermark, when even the first unsummarised pair exceeds the prompt
    budget whole, when the summariser returns blank text, or when the last
    summary proposal was rejected and no fresh trigger window has accumulated
    (see :func:`_guard_rejected_summary`; pass ``regenerate=True`` for an
    explicit user request).  The LLM call is made lock-free (D9); only the
    inert proposal row takes the writer lock, briefly, inside the store.
    Creating it supersedes any still-pending summary proposal for the
    conversation (store semantics — the rebase).  Coverage is the largest
    oldest prefix the §c.2 budget keeps whole (see
    :func:`_summarise_coverage`); when everything past the watermark fits —
    the common case — that is all of it, and ``summary_through_seq`` is the
    last assistant covered.
    """

    _ = meter  # recorded via the caller's metered drafter (see _complete_summary)
    conversation = _require_conversation(store, project_id, conversation_id)
    messages = _list_all_messages(store, project_id, conversation_id)
    unsummarised = [m for m in messages if m.seq > conversation.summary_through_seq]
    # Coverage first: with nothing past the watermark the honest refusal is
    # "nothing to summarise", not the rejection cooldown message.
    user_message, through_seq = _summarise_coverage(unsummarised, conversation.summary)
    _guard_rejected_summary(store, project_id, conversation_id, messages, regenerate=regenerate)
    payload = _complete_summary(drafter, user_message, max_retries=max_retries)
    summary_text = payload.summary.strip()
    if not summary_text:
        raise PromotionRefusedError("summariser returned a blank summary (G1 refused)")

    return store.create_proposal(
        project_id,
        conversation_id,
        kind="summary",
        payload={
            "summary": summary_text,
            "summary_through_seq": through_seq,
            "memory_node_id": None,
        },
    )


def _summary_payload_parts(payload: Any) -> tuple[str, int]:
    if not isinstance(payload, dict):
        raise ChatStoreError("summary proposal payload must be an object")
    summary = payload.get("summary")
    through_seq = payload.get("summary_through_seq")
    if not isinstance(summary, str) or not summary.strip():
        raise ChatStoreError("summary proposal payload has no summary text")
    if isinstance(through_seq, bool) or not isinstance(through_seq, int):
        raise ChatStoreError("summary proposal payload has no integer summary_through_seq")
    return summary, through_seq


def _apply_summary_locked(
    conn: psycopg.Connection,
    project_id: UUID,
    proposal_id: UUID,
    conversation_id: UUID,
    payload: Any,
) -> UUID:
    """Mint the memory node + advance the watermark.  Caller holds the lock."""

    summary_text, through_seq = _summary_payload_parts(payload)

    conv_row = conn.execute(
        "SELECT summary, summary_through_seq FROM conversations WHERE id = %s AND project_id = %s",
        (conversation_id, project_id),
    ).fetchone()
    if conv_row is None:  # pragma: no cover - checked by caller under same lock
        raise ConversationNotFoundError(
            f"conversation {conversation_id} not found in project {project_id}"
        )
    current_watermark = int(_field(conv_row, "summary_through_seq", 1))
    current_summary = _field(conv_row, "summary", 0)

    # Same predicate as store.update_summary (§b.3), re-evaluated at apply
    # time so a proposal that has gone stale refuses instead of rewinding.
    if through_seq < 1:
        raise SummaryWatermarkError("summary_through_seq must be >= 1")
    if through_seq < current_watermark:
        raise SummaryWatermarkError(
            "summary proposal is stale: watermark has already advanced past it"
        )
    if through_seq == current_watermark and summary_text == current_summary:
        raise SummaryWatermarkError("summary already recorded at this watermark")
    max_row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM messages "
        "WHERE conversation_id = %s AND project_id = %s",
        (conversation_id, project_id),
    ).fetchone()
    if through_seq > int(_field(max_row, "max_seq", 0)):
        raise SummaryWatermarkError("summary_through_seq exceeds last message")
    target = conn.execute(
        "SELECT role FROM messages WHERE conversation_id = %s AND project_id = %s AND seq = %s",
        (conversation_id, project_id, through_seq),
    ).fetchone()
    if target is None or _field(target, "role", 0) != "assistant":
        raise SummaryWatermarkError("summary_through_seq must name an assistant message")

    node_id = _mint_node(conn, project_id, _memory_slug(proposal_id), "memory")
    _insert_version1(conn, project_id, node_id, summary_text)

    conn.execute(
        "UPDATE conversations SET summary = %s, summary_through_seq = %s, "
        "updated_at = now() WHERE id = %s AND project_id = %s",
        (summary_text, through_seq, conversation_id, project_id),
    )
    emit_event(
        conn,
        project_id,
        MEMORY_COMPACTED,
        {
            "conversation_id": str(conversation_id),
            "node_id": str(node_id),
            "summary_through_seq": int(through_seq),
        },
    )
    emit_event(
        conn,
        project_id,
        CONVERSATION_SUMMARY_UPDATED,
        {"conversation_id": str(conversation_id), "summary_through_seq": int(through_seq)},
    )
    return node_id


# --- G2: synthesis proposal + apply --------------------------------------------


@dataclass(frozen=True, slots=True)
class SynthesisClaim:
    """One claim as rendered into a synthesis body (``render_synthesis_body`` input)."""

    claim_id: UUID | str
    text: str
    document_slug: str
    ref: str | None = None  # derived via claim_ref when omitted


def _claim_view(claim: Any) -> tuple[str, str, str, str]:
    """(claim_id str, text, document_slug, ref) from a claim-like object."""

    raw_id = getattr(claim, "claim_id", None)
    if raw_id is None:
        raw_id = claim.id
    claim_key = str(UUID(str(raw_id)))
    text = str(claim.text)
    slug = str(claim.document_slug)
    ref = getattr(claim, "ref", None) or claim_ref(UUID(claim_key))
    return claim_key, text, slug, str(ref)


def render_synthesis_body(payload: dict, claims: Sequence[Any]) -> str:
    """Deterministically render a synthesis page body from its payload (§f.4).

    Claims render in payload order as ``- {text} [{ref}] ({document_slug})``
    lines under the title (blank line after the title).  The body contains
    no model-authored assertion — every line is an existing claim the
    conversation cited and answer-time verification already checked — so
    no entailment judge is required (D7 by construction).  Payload claims
    with no matching entry in ``claims`` are skipped by this pure renderer;
    the apply path refuses instead (see :func:`apply_proposal`).
    """

    by_id: dict[str, tuple[str, str, str]] = {}
    for claim in claims:
        claim_key, text, slug, ref = _claim_view(claim)
        by_id.setdefault(claim_key, (text, slug, ref))

    title = str(payload.get("title") or "")
    lines: list[str] = []
    if title:
        lines.append(title)
    bullets: list[str] = []
    for raw_id in payload.get("claim_ids") or []:
        try:
            claim_key = str(UUID(str(raw_id)))
        except (ValueError, TypeError, AttributeError):
            continue
        view = by_id.get(claim_key)
        if view is None:
            continue
        text, slug, ref = view
        bullets.append(f"- {text} [{ref}] ({slug})")
    if bullets:
        if lines:
            lines.append("")
        lines.extend(bullets)
    return "\n".join(lines)


def propose_synthesis(
    store: ConversationStore,
    project_id: UUID,
    conversation_id: UUID,
    *,
    title: str,
) -> ChatProposal:
    """Create a G2 synthesis proposal over the conversation's verified citations.

    Refused (``PromotionRefusedError``) unless the conversation contains at
    least one verified citation id across stored assistant messages (the
    gate is over citation ids, not tier letters — a general-tier-only
    conversation cites nothing and is refused), or the title is blank.
    ``claim_ids`` are first-seen order, deduped, capped at 50;
    ``document_slugs`` is aligned 1:1 with ``claim_ids`` (the slug snapshot
    from the turn that first cited each claim).
    """

    _require_conversation(store, project_id, conversation_id)
    if not isinstance(title, str) or not title.strip():
        raise PromotionRefusedError("synthesis title must be non-blank text (G2 refused)")

    messages = _list_all_messages(store, project_id, conversation_id)
    claim_ids: list[str] = []
    document_slugs: list[str] = []
    seen: set[str] = set()
    for message in messages:
        if message.role != "assistant":
            continue
        for citation in message.citations:
            try:
                claim_key = str(UUID(str(citation.claim_id)))
            except (ValueError, TypeError, AttributeError):
                continue
            if claim_key in seen:
                continue
            seen.add(claim_key)
            claim_ids.append(claim_key)
            document_slugs.append(citation.document_slug)
            if len(claim_ids) >= _MAX_SYNTHESIS_CLAIMS:
                break
        if len(claim_ids) >= _MAX_SYNTHESIS_CLAIMS:
            break

    if not claim_ids:
        raise PromotionRefusedError(
            "conversation has no verified citations to synthesise (G2 refused)"
        )

    return store.create_proposal(
        project_id,
        conversation_id,
        kind="synthesis",
        payload={
            "title": title.strip(),
            "claim_ids": claim_ids[:_MAX_SYNTHESIS_CLAIMS],
            "document_slugs": document_slugs[:_MAX_SYNTHESIS_CLAIMS],
        },
    )


def _synthesis_payload_parts(payload: Any) -> tuple[str, list[UUID]]:
    if not isinstance(payload, dict):
        raise ChatStoreError("synthesis proposal payload must be an object")
    title = payload.get("title")
    raw_ids = payload.get("claim_ids")
    if not isinstance(title, str) or not title.strip():
        raise ChatStoreError("synthesis proposal payload has no title")
    if not isinstance(raw_ids, (list, tuple)):
        raise ChatStoreError("synthesis proposal payload has no claim_ids list")
    claim_ids: list[UUID] = []
    for raw in raw_ids:
        try:
            claim_ids.append(UUID(str(raw)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ChatStoreError(f"synthesis payload claim_id {raw!r} is not a UUID") from exc
    if not claim_ids:
        raise PromotionRefusedError("synthesis proposal cites no claims (G2 refused)")
    if len(claim_ids) > _MAX_SYNTHESIS_CLAIMS:
        # The create path caps at 50; apply enforces the same bound so a
        # hand-written payload cannot mint an unbounded ledger.
        raise PromotionRefusedError(
            f"synthesis proposal cites more than {_MAX_SYNTHESIS_CLAIMS} claims (G2 refused)"
        )
    if len(set(claim_ids)) != len(claim_ids):
        raise ChatStoreError("synthesis proposal payload has duplicate claim_ids")
    return title, claim_ids


def _fetch_claims_for_apply(
    conn: psycopg.Connection, project_id: UUID, claim_ids: Sequence[UUID]
) -> list[SynthesisClaim]:
    """The payload's claims, in payload order, project-scoped reads only."""

    rows = conn.execute(
        """
        SELECT c.id, c.text, c.document_id, d.source_uri, cn.status
        FROM claims c
        JOIN documents d ON d.id = c.document_id AND d.project_id = c.project_id
        JOIN nodes cn ON cn.id = c.citation_node_id AND cn.project_id = c.project_id
        WHERE c.project_id = %s AND c.id = ANY(%s)
        """,
        (project_id, list(claim_ids)),
    ).fetchall()
    by_id: dict[str, SynthesisClaim] = {}
    status_by_id: dict[str, str] = {}
    for row in rows:
        claim_id = UUID(str(_field(row, "id", 0)))
        by_id[str(claim_id)] = SynthesisClaim(
            claim_id=claim_id,
            text=str(_field(row, "text", 1)),
            document_slug=document_slug(str(_field(row, "source_uri", 3))),
        )
        status_by_id[str(claim_id)] = str(_field(row, "status", 4))

    ordered: list[SynthesisClaim] = []
    for claim_id in claim_ids:
        claim = by_id.get(str(claim_id))
        if claim is None:
            raise PromotionRefusedError(
                f"claim {claim_id} cited by this proposal no longer exists (G2 refused)"
            )
        # Revalidated at apply time (the rebase): a claim whose citation
        # node was archived/retracted since proposal must not be re-minted
        # as support for a fresh synthesis node (same exclusion the
        # carry-over path applies at read time).
        node_status = status_by_id[str(claim_id)]
        if node_status in EXCLUDED_NODE_STATUSES:
            raise PromotionRefusedError(
                f"claim {claim_id} sits on a {node_status} citation node (G2 refused)"
            )
        ordered.append(claim)
    return ordered


def _require_cited_claims(
    conn: psycopg.Connection,
    project_id: UUID,
    conversation_id: UUID,
    claim_ids: Sequence[UUID],
) -> None:
    """Every payload claim must be a stored citation of this conversation.

    Re-derives the G2 gate at apply time from the stored assistant-message
    citations (the same source :func:`propose_synthesis` reads), so a
    payload minted by direct store writes with arbitrary in-project claim
    ids cannot bypass the verified-citation gate.
    """

    rows = conn.execute(
        "SELECT citations FROM messages WHERE project_id = %s "
        "AND conversation_id = %s AND role = 'assistant'",
        (project_id, conversation_id),
    ).fetchall()
    allowed: set[str] = set()
    for row in rows:
        snapshot = _field(row, "citations", 0)
        if isinstance(snapshot, str):
            try:
                snapshot = json.loads(snapshot)
            except ValueError:
                continue
        if not isinstance(snapshot, (list, tuple)):
            continue
        for item in snapshot:
            if isinstance(item, dict) and item.get("claim_id") is not None:
                try:
                    allowed.add(str(UUID(str(item["claim_id"]))))
                except (ValueError, TypeError, AttributeError):
                    continue
    for claim_id in claim_ids:
        if str(claim_id) not in allowed:
            raise PromotionRefusedError(
                f"claim {claim_id} was not a verified citation in this conversation (G2 refused)"
            )


def _apply_synthesis_locked(
    conn: psycopg.Connection,
    project_id: UUID,
    proposal_id: UUID,
    conversation_id: UUID,
    payload: Any,
) -> UUID:
    """Mint the synthetic node + ledger blocks + sources.  Caller holds the lock."""

    _title, claim_ids = _synthesis_payload_parts(payload)
    _require_cited_claims(conn, project_id, conversation_id, claim_ids)
    claims = _fetch_claims_for_apply(conn, project_id, claim_ids)

    node_id = _mint_node(conn, project_id, _synthesis_slug(proposal_id), "synthetic")
    for position, claim in enumerate(claims):
        conn.execute(
            "INSERT INTO ledger_blocks (project_id, node_id, claim_id, position, block_type) "
            "VALUES (%s, %s, %s, %s, 'claim')",
            (project_id, node_id, claim.claim_id, position),
        )

    document_ids: list[UUID] = []
    rows = conn.execute(
        "SELECT DISTINCT document_id FROM claims WHERE project_id = %s AND id = ANY(%s)",
        (project_id, claim_ids),
    ).fetchall()
    for row in rows:
        document_ids.append(UUID(str(_field(row, "document_id", 0))))
    for document_id in sorted(document_ids, key=str):
        conn.execute(
            "INSERT INTO node_sources (project_id, node_id, document_id) "
            "VALUES (%s, %s, %s) ON CONFLICT (node_id, document_id) DO NOTHING",
            (project_id, node_id, document_id),
        )

    rendered = render_synthesis_body(payload if isinstance(payload, dict) else {}, claims)
    _insert_version1(conn, project_id, node_id, rendered)

    conn.execute(
        "UPDATE conversations SET updated_at = now() WHERE id = %s AND project_id = %s",
        (conversation_id, project_id),
    )
    return node_id


# --- apply / decide entry points -------------------------------------------------


def apply_proposal(
    store: ConversationStore,
    project_id: UUID,
    proposal_id: UUID,
    *,
    conn: psycopg.Connection | None = None,
) -> ChatProposal:
    """Apply one pending proposal in a single writer-lock transaction (§f.4).

    G1 mints the ``memory`` node (slug ``chat-memory-<proposal_id[:12]>``,
    version-1 render = summary text, no ``node_sources`` — the memory
    exception), advances the watermark under the same predicate as
    ``store.update_summary``, and emits ``memory.compacted`` +
    ``conversation.summary_updated`` + ``conversation.proposal_decided``.
    G2 mints the ``synthetic`` node (slug ``chat-synthesis-<...>``) with
    claim ``ledger_blocks`` in payload order, ``node_sources`` from the
    claims' documents, and the deterministic-render version 1, emitting
    ``conversation.proposal_decided``.  Messages are never deleted.

    ``conn`` defaults to the SQL store's shared connection (contract
    §b.3 connection shape); pass it explicitly for other store shapes.
    Raises ``ProposalNotFoundError`` (unknown/cross-project),
    ``ConversationNotFoundError`` (archived parent), ``ChatStoreError``
    (non-pending or malformed payload), ``SummaryWatermarkError``
    (stale G1 watermark), or ``PromotionRefusedError`` (G2 claim gone).
    """

    resolved = _resolve_conn(store, conn)
    if resolved is None:
        raise ChatStoreError(
            "apply_proposal requires a database connection (pass conn= or use SqlConversationStore)"
        )
    conn = resolved
    try:
        pid = UUID(str(project_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ChatStoreError(f"invalid project_id {project_id!r}") from exc
    try:
        prop_id = UUID(str(proposal_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ProposalNotFoundError(f"invalid proposal_id {proposal_id!r}") from exc

    try:
        with with_writer_lock(pid, conn=conn):
            row = conn.execute(
                f"SELECT {_PROPOSAL_COLUMNS} FROM chat_proposals WHERE id = %s AND project_id = %s",
                (prop_id, pid),
            ).fetchone()
            if row is None:
                raise ProposalNotFoundError(f"proposal {prop_id} not found in project {pid}")
            status = str(_field(row, "status", 4))
            if status != "pending":
                raise ChatStoreError(f"proposal {prop_id} is not pending (status {status!r})")
            kind = str(_field(row, "kind", 3))
            conversation_id = UUID(str(_field(row, "conversation_id", 2)))
            payload = _field(row, "payload", 5)

            parent = conn.execute(
                "SELECT status FROM conversations WHERE id = %s AND project_id = %s",
                (conversation_id, pid),
            ).fetchone()
            if parent is None or _field(parent, "status", 0) != "active":
                raise ConversationNotFoundError(
                    f"conversation {conversation_id} not found in project {pid}"
                )

            if kind == "summary":
                node_id = _apply_summary_locked(conn, pid, prop_id, conversation_id, payload)
            elif kind == "synthesis":
                node_id = _apply_synthesis_locked(conn, pid, prop_id, conversation_id, payload)
            else:  # pragma: no cover - DB CHECK domain makes this unreachable
                raise ChatStoreError(f"unknown proposal kind {kind!r}")

            # applied_node_id has no FK (migration 005); verify the link in
            # code so it can never name a missing or cross-project node.
            _require_project_node(conn, pid, node_id)
            conn.execute(
                "UPDATE chat_proposals SET status = 'applied', decided_at = now(), "
                "applied_node_id = %s WHERE id = %s AND project_id = %s",
                (node_id, prop_id, pid),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = now() WHERE id = %s AND project_id = %s",
                (conversation_id, pid),
            )
            emit_event(
                conn,
                pid,
                CONVERSATION_PROPOSAL_DECIDED,
                {"proposal_id": str(prop_id), "status": "applied"},
            )
    except ChatStoreError:
        raise
    except psycopg.Error as exc:
        raise ChatStoreError(f"could not apply proposal: {exc}") from exc

    decided = store.get_proposal(pid, prop_id)
    if decided is None:  # pragma: no cover - just committed under the same lock
        raise ChatStoreError(f"proposal {prop_id} vanished after apply")
    return decided


def decide_proposal(
    store: ConversationStore,
    project_id: UUID,
    proposal_id: UUID,
    *,
    decision: str,
    conn: psycopg.Connection | None = None,
) -> ChatProposal:
    """Decide one pending proposal: ``"rejected"`` delegates to the store,
    ``"applied"`` runs :func:`apply_proposal`'s transaction.  This is the
    single entry point HTTP/CLI layers should call (D9: the pending row
    itself never holds the lock; approval rebases by re-validating the
    payload under the lock at apply time).
    """

    if decision == "rejected":
        return store.decide_proposal(project_id, proposal_id, decision="rejected")
    if decision == "applied":
        return apply_proposal(store, project_id, proposal_id, conn=conn)
    raise ChatStoreError(f"decision must be one of ('applied', 'rejected'), got {decision!r}")
