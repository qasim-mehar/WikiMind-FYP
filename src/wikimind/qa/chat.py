"""Conversational turn engine (CRM-1 P2): router, rewriter, qa-v1 turn.

This module implements the frozen CRM-1 contract (§b.4/§c/§f) turn state
machine on top of the existing one-shot pipeline pieces:

* ``classify_turn`` — deterministic-first router (meta / followup /
  standalone), no LLM, no embedder.
* ``rewrite_followup`` — metered ``qa.rewrite`` call resolving a follow-up
  against conversation history into a standalone question (or an ambiguous
  clarifying question).
* ``answer_turn`` — load context -> classify -> (rewrite) -> retrieve with
  prior-citation carry-over -> compose qa-v1 -> verify citations -> persist
  atomically via the P1 store protocol -> best-effort brief/G1 hooks.

The qa-v0 prompt and ``answer_question`` are untouched; retrieval reuses the
named pipeline helpers only. P7 (Wave 2) owns brief update and G1 summary
proposal generation: ``answer_turn`` calls them best-effort through late
imports (``wikimind.chat.brief.update_brief(store, project_id,
conversation_id)`` and ``wikimind.chat.promote.propose_summary(store,
project_id, conversation_id, *, drafter, meter)``) and swallows failures, so
their absence in Wave 1 never fails a turn.

P1 parallel-lane note: the canonical ``Message``/``StoredCitation`` types
and §f constants live in ``wikimind.chat.store``. Until P1 merges, the
contract-verbatim fallback definitions below are used; the canonical import
wins automatically afterwards. No P1-owned file is touched by this lane.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, TypeVar
from uuid import UUID

import psycopg
from pydantic import BaseModel, ValidationError

from ..index.retrieve import k_hop_expansion
from ..llm.cost import CostMeter
from ..llm.errors import ResponseFormatError, WikiMindLLMError
from ..llm.protocols import Embedder, LLMClient
from . import reasoning
from .entail import (
    DEFAULT_SUPPORT_MAX_CLAIMS,
    SupportChecker,
    SupportPolicy,
    SupportReport,
    SupportStatus,
    SupportTarget,
    resolve_policy,
)
from .errors import (
    AnswerFormatError,
    AnswerGenerationError,
    QAError,
    QARetrievalError,
)
from .pipeline import (
    DEFAULT_CLAIM_CAP,
    DEFAULT_NODE_QUOTA,
    EXCLUDED_NODE_STATUSES,
    QA_MAX_ATTEMPTS,
    VALIDATION_RETRIES,
    ClaimRecord,
    _gather_claims_page,
    citation_hub_scores,
    claim_text_scores,
    document_slug,
    hub_attached_claim_texts,
    seed_node_ids_with_scores,
)
from .prompts import (
    CALL_SITE_CHAT,
    CALL_SITE_REWRITE,
    CHAT_PROMPT_VERSION,
    QA_CHAT_PROMPT,
    REWRITE_PROMPT,
    REWRITE_PROMPT_VERSION,
    AnswerPayload,
    ChatPayload,
    PromptClaim,
    RewritePayload,
    build_chat_user_message,
    build_rewrite_user_message,
    claim_ref,
)
from .verify import (
    extract_cited_ids,
    map_cited_id,
    strip_unverified_refs,
    verify_citations,
)

try:
    from ..chat.store import (
        CARRY_OVER_MAX_CLAIMS,
        DEFAULT_CONTEXT_TURNS,
        SUMMARY_TRIGGER_TURNS,
        ConversationContext,
        Message,
        StoredCitation,
    )
except ModuleNotFoundError as exc:  # pragma: no cover - only before P1 merges
    if exc.name not in {"wikimind.chat", "wikimind.chat.store"}:
        raise
    DEFAULT_CONTEXT_TURNS = 12
    SUMMARY_TRIGGER_TURNS = 20
    CARRY_OVER_MAX_CLAIMS = 20

    @dataclass(frozen=True, slots=True)
    class StoredCitation:  # contract §b.2 shape
        claim_id: str
        document_slug: str

    @dataclass(frozen=True, slots=True)
    class Message:  # contract §b.2 shape
        id: UUID
        project_id: UUID
        conversation_id: UUID
        seq: int
        role: str
        content: str
        turn_kind: str | None
        standalone_question: str | None
        tier: str | None
        sufficient: bool | None
        citations: tuple[StoredCitation, ...]
        created_at: datetime

    @dataclass(frozen=True, slots=True)
    class ConversationContext:  # contract §b.2 shape (conversation unused here)
        conversation: Any
        summary: str | None
        messages: tuple[Message, ...]


if TYPE_CHECKING:
    try:
        from ..chat.store import ConversationStore
    except ImportError:  # pragma: no cover - before P1 merges
        ConversationStore = Any  # type: ignore[assignment,misc]

TurnKind = Literal["meta", "followup", "standalone"]
Tier = Literal["A", "B", "C", "meta", "clarify"]

INSUFFICIENT_ANSWER = (
    "The compiled wiki does not contain enough verified evidence to answer this question."
)
_FALLBACK_CLARIFYING = "Which topic do you mean? Please name it and I will retry."
_META_EMPTY_FALLBACK = "The conversation above does not contain enough context to answer that."

_VALIDATION_NUDGE = (
    "\n\nYour previous response did not match the required JSON shape. "
    "Return only the required JSON object."
)

__all__ = [
    "CARRY_OVER_MAX_CLAIMS",
    "DEFAULT_CONTEXT_TURNS",
    "INSUFFICIENT_ANSWER",
    "SUMMARY_TRIGGER_TURNS",
    "ChatCitation",
    "ChatTurnResult",
    "ConversationContext",
    "Message",
    "RewriteResult",
    "StoredCitation",
    "Tier",
    "TurnKind",
    "answer_turn",
    "classify_turn",
    "rewrite_followup",
    "tier_label_for",
]


@dataclass(frozen=True, slots=True)
class RewriteResult:
    standalone_question: str  # ambiguous -> raw user text, trimmed
    ambiguous: bool
    clarifying_question: str | None  # non-empty iff ambiguous


@dataclass(frozen=True, slots=True)
class ChatCitation:  # verified citations only (Ruling 21)
    claim_id: str  # full UUID canonical (Ruling 22)
    ref: str  # short c-<12hex> ref shown to the model
    document_slug: str
    node_status: str  # active|stale|superseded (never archived/retracted)


@dataclass(frozen=True, slots=True)
class ChatTurnResult:
    conversation_id: UUID
    user_message: Message
    assistant_message: Message
    answer: str
    standalone_question: str
    tier: Tier
    tier_label: str  # §c.4 — server-computed, never client-inferred
    sufficient: bool
    citations: tuple[ChatCitation, ...]
    unverified_removed: int
    clarifying: bool  # True iff tier == "clarify"
    shadow_cost_usd: float  # PER-TURN delta (meter snapshot before/after)
    ledger_events: int  # PER-TURN delta, same snapshot rule
    # P2 answer-time support check (zero/empty when the policy is "off").
    support: SupportReport = field(default_factory=SupportReport)
    verified_citations: int = 0
    supported_citations: int = 0
    support_stripped: int = 0
    support_unverifiable: int = 0


@dataclass(frozen=True, slots=True)
class _SummaryMarker:
    """Synthetic non-empty history marker for summary-only contexts (§b.4).

    ``classify_turn`` only inspects history emptiness, so the marker carries
    just enough surface to be a harmless history element; it is never passed
    to a prompt builder.
    """

    role: str = "system"
    seq: int = 0
    content: str = ""
    citations: tuple[Any, ...] = ()


def _summary_marker() -> _SummaryMarker:
    return _SummaryMarker()


# --- classify_turn (§c.5 normative pattern table, case-insensitive) -----------

_META_KEYWORD_RE = re.compile(r"\b(?:summari[sz]e|summary|repeat|recap)\b", re.IGNORECASE)
_META_REFERENT_RE = re.compile(
    r"\b(?:above|earlier)\b"
    r"|\bso\s+far\b"
    r"|\bthis\s+conversation\b"
    r"|\bwhat\s+we\s+(?:said|covered|discussed)\b"
    r"|\bwhat\s+did\s+i\s+ask\b",
    re.IGNORECASE,
)
_META_WHAT_RE = re.compile(
    r"^what\s+(?:have|did)\s+(?:we|i)\s+(?:covered|discussed|asked)\b", re.IGNORECASE
)
_META_LIST_RE = re.compile(r"^list\s+(?:the\s+)?(?:questions|topics)\b", re.IGNORECASE)
_ANAPHORIC_RE = re.compile(
    r"\b(?:it|its|that|those|these|this|they|them|their|he|she|his|her|him)\b",
    re.IGNORECASE,
)
_START_RE = re.compile(
    r"^(?:and|also|then)\b|^but\s+what\b|^what\s+about\b|^how\s+about\b", re.IGNORECASE
)
_COMPARE_RE = re.compile(r"\bcompar(?:e|ing|ison)", re.IGNORECASE)
_COMPARE_REFERENT_RE = re.compile(r"\b(?:those|these|both|them)\b|\bthe\s+two\b", re.IGNORECASE)
_QUOTED_TITLE_RE = re.compile(r'"[^"]+"|“[^”]+”|‘[^’]+’|\'[^\']+\'')


def _is_meta(text: str) -> bool:
    if _META_KEYWORD_RE.search(text) and _META_REFERENT_RE.search(text):
        return True
    return bool(_META_WHAT_RE.search(text) or _META_LIST_RE.search(text))


def _is_ellipsis_fragment(text: str) -> bool:
    words = text.split()
    if not words or len(words) > 4:
        return False
    if _QUOTED_TITLE_RE.search(text):
        return False
    # Frozen proxy for "no named entity": no capitalised word after position 0.
    for token in words[1:]:
        stripped = token.lstrip("\"'“‘([{")
        if stripped[:1].isalpha() and stripped[:1].isupper():
            return False
    return True


def classify_turn(text: str, history: Sequence[Message]) -> TurnKind:
    """Route one user turn deterministically (§c.5). No LLM, no embedder.

    Empty history (and, via ``answer_turn``'s marker, no summary) always
    routes to ``"standalone"``; otherwise meta beats followup beats
    standalone.
    """

    if not history:
        return "standalone"
    trimmed = text.strip()
    if not trimmed:
        return "standalone"
    if _is_meta(trimmed):
        return "meta"
    if (
        _ANAPHORIC_RE.search(trimmed)
        or _START_RE.search(trimmed)
        or _is_ellipsis_fragment(trimmed)
        or (_COMPARE_RE.search(trimmed) and _COMPARE_REFERENT_RE.search(trimmed))
    ):
        return "followup"
    return "standalone"


# --- metered drafter calls with the house one-validation-retry pattern --------

ModelT = TypeVar("ModelT", bound=BaseModel)


def _complete_validated(
    drafter: LLMClient,
    *,
    system: str,
    user: str,
    schema_type: type[ModelT],
    call_site: str,
    prompt_version: str,
    max_retries: int,
    kind_label: str,
) -> ModelT:
    current = user
    last_error: ValidationError | ResponseFormatError | None = None
    for _ in range(VALIDATION_RETRIES + 1):
        try:
            result = drafter.complete(
                system=system,
                user=current,
                response_schema=schema_type,
                call_site=call_site,
                max_retries=max_retries,
                meta={"arm": "chat", "prompt_version": prompt_version},
            )
        except ResponseFormatError as exc:
            last_error = exc
            current = user + _VALIDATION_NUDGE
            continue
        except WikiMindLLMError as exc:
            raise AnswerGenerationError(
                f"{kind_label} generation failed: {exc}", cause=exc
            ) from exc
        try:
            return schema_type.model_validate(result.json)
        except ValidationError as exc:
            last_error = exc
            current = user + _VALIDATION_NUDGE
    raise AnswerFormatError(
        f"the drafter did not return a valid {kind_label} after one retry: {last_error}"
    )


def rewrite_followup(
    *,
    history: Sequence[Message],
    summary: str | None,
    text: str,
    drafter: LLMClient,
    meter: CostMeter,
    max_retries: int = QA_MAX_ATTEMPTS,
) -> RewriteResult:
    """Rewrite a follow-up into a standalone question (§b.4/§c.3).

    ``meter`` is part of the frozen signature: the production drafter is
    wired to the same meter by the caller, so the ``qa.rewrite`` call is
    recorded there. Post-validation clamp (§c.3): ambiguous forces a
    non-empty clarifying question (frozen fallback) and echoes the raw
    trimmed follow-up; unambiguous clears the clarifying question. A blank
    standalone from the model is defensively treated as ambiguous.
    """

    _ = meter  # recorded via the caller's metered drafter (see docstring)
    user_message = build_rewrite_user_message(summary=summary, messages=history, text=text)
    payload = _complete_validated(
        drafter,
        system=REWRITE_PROMPT,
        user=user_message,
        schema_type=RewritePayload,
        call_site=CALL_SITE_REWRITE,
        prompt_version=REWRITE_PROMPT_VERSION,
        max_retries=max_retries,
        kind_label="rewrite",
    )
    standalone = payload.standalone_question.strip()
    if payload.ambiguous or not standalone:
        clarifying = (payload.clarifying_question or "").strip() or _FALLBACK_CLARIFYING
        return RewriteResult(
            standalone_question=text.strip(),
            ambiguous=True,
            clarifying_question=clarifying,
        )
    return RewriteResult(
        standalone_question=standalone,
        ambiguous=False,
        clarifying_question=None,
    )


def _compose_chat(drafter: LLMClient, user_message: str, *, max_retries: int) -> ChatPayload:
    return _complete_validated(
        drafter,
        system=QA_CHAT_PROMPT,
        user=user_message,
        schema_type=ChatPayload,
        call_site=CALL_SITE_CHAT,
        prompt_version=CHAT_PROMPT_VERSION,
        max_retries=max_retries,
        kind_label="answer",
    )


# --- tiers (§c.4, code-authoritative) ------------------------------------------


def tier_label_for(tier: Tier | str, sufficient: bool, answer: str | None = None) -> str:
    """Server-computed epistemic label for a stored/result turn (§c.4).

    Tier C needs the answer text to distinguish the general-knowledge row
    from the insufficient-evidence row, hence the optional ``answer``.
    """

    if tier == "meta":
        return "From conversation"
    if tier == "clarify":
        return "Needs clarification"
    if tier == "A":
        return "Grounded" if sufficient else "Insufficient evidence"
    if tier == "B":
        return "Mixed — grounded + general" if sufficient else "Mixed — insufficient evidence"
    if tier == "C":
        return "Insufficient evidence" if answer == INSUFFICIENT_ANSWER else "General knowledge"
    raise ValueError(f"unknown tier: {tier!r}")


_BRACKET_REF_RE = re.compile(r"\[c-[0-9a-fA-F]{4,}\]", re.IGNORECASE)
_BARE_REF_RE = re.compile(r"(?<![\w\[])c-[0-9a-fA-F]{4,}(?![\w-])", re.IGNORECASE)


def _normalize_ref(token: str) -> str:
    return token.strip().lower().removeprefix("c-")


def _strip_shaped_refs(text: str, provided: Sequence[PromptClaim] | None) -> tuple[str, set[str]]:
    """Strip shaped ``c-`` refs the frozen verify helper can leave behind.

    ``verify.strip_unverified_refs`` only removes a bracket token when a
    non-word character (or end) follows ``]``, so ``[c-1234abcd]more``
    survives, and bare ``c-…`` tokens are never touched. Tiers
    C/meta/clarify must contain zero ``c-`` refs (§c.4 invariant), so those
    sections are post-stripped here: every bracketed or bare shaped ref is
    removed unless ``provided`` is given and the token maps to a provided
    claim (grounded prose citing by unique prefix stays intact). Returns
    the cleaned text and the distinct normalized ids removed.
    """

    removed: set[str] = set()

    def keep(token: str) -> bool:
        return provided is not None and map_cited_id(token, provided) is not None

    def bracket_repl(match: re.Match[str]) -> str:
        inner = match.group(0)[1:-1]
        if keep(inner):
            return match.group(0)
        removed.add(_normalize_ref(inner))
        return ""

    def bare_repl(match: re.Match[str]) -> str:
        if keep(match.group(0)):
            return match.group(0)
        removed.add(_normalize_ref(match.group(0)))
        return ""

    cleaned = _BRACKET_REF_RE.sub(bracket_repl, text)
    cleaned = _BARE_REF_RE.sub(bare_repl, cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    return cleaned.strip(), removed


@dataclass(frozen=True, slots=True)
class _AssembledAnswer:
    answer: str
    tier: Tier
    tier_label: str
    sufficient: bool
    citations: tuple[ChatCitation, ...]
    unverified_removed: int
    raw_sufficient: bool = True  # model-proposed sufficiency, pre-tier-clamp
    support: SupportReport = field(default_factory=SupportReport)
    verified_citations: int = 0
    supported_citations: int = 0
    support_stripped: int = 0
    support_unverifiable: int = 0


def _assemble_chat_answer(
    payload: ChatPayload,
    prompt_claims: Sequence[PromptClaim],
    provided: Sequence[ClaimRecord],
    *,
    meta: bool = False,
    support: SupportChecker | None = None,
) -> _AssembledAnswer:
    """Apply the frozen §c.4 verification adapter and tier table.

    ``support`` adds the P2 claim-support check between verification and the
    tier table: only SUPPORTED citations survive into the tier decision, so a
    grounded section with zero supported citations can never be tier A or B.
    """

    if meta:
        grounded_ids = extract_cited_ids(payload.grounded, payload.citations)
        general_clean, general_removed = _strip_shaped_refs(payload.general, None)
        answer = general_clean or _META_EMPTY_FALLBACK
        return _AssembledAnswer(
            answer=answer,
            tier="meta",
            tier_label=tier_label_for("meta", True, answer),
            sufficient=True,
            citations=(),
            unverified_removed=len(grounded_ids) + len(general_removed),
            raw_sufficient=payload.sufficient,
        )

    ref_to_uuid = {record.ref: str(record.claim_id) for record in provided}
    # AnswerPayload requires min_length=1; a blank grounded section verifies
    # against a single space so array-only citations are still slug-checked
    # and counted correctly instead of being blanket-counted as removed.
    grounded_payload = AnswerPayload(
        answer=payload.grounded if payload.grounded else " ",
        sufficient=payload.sufficient,
        citations=payload.citations,
    )
    verified_result = verify_citations(grounded_payload, prompt_claims, claim_ids=ref_to_uuid)
    grounded_clean, extra_removed = _strip_shaped_refs(verified_result.answer, prompt_claims)
    fabricated_ids = {
        _normalize_ref(token)
        for token in extract_cited_ids(payload.grounded, payload.citations)
        if map_cited_id(token, prompt_claims) is None
    }
    removed_grounded = verified_result.unverified_removed + len(extra_removed - fabricated_ids)
    verified = verified_result.citations
    support_report = SupportReport()
    if support is not None:
        records_by_uuid = {str(record.claim_id): record for record in provided}
        targets = tuple(
            SupportTarget(
                ref=records_by_uuid[citation.claim_id].ref,
                claim_id=citation.claim_id,
                text=records_by_uuid[citation.claim_id].text,
            )
            for citation in verified
            if citation.claim_id in records_by_uuid
        )
        support_report = support.check(answer=verified_result.answer, targets=targets)
        supported_ids = support_report.supported_claim_ids
        verified = tuple(citation for citation in verified if citation.claim_id in supported_ids)
        grounded_clean = strip_unverified_refs(grounded_clean, support_report.stripped_refs)

    general_clean, general_removed = _strip_shaped_refs(payload.general, None)
    removed_general = len(general_removed)

    records_by_id = {str(record.claim_id): record for record in provided}
    chat_citations: list[ChatCitation] = []
    for citation in verified:
        record = records_by_id.get(citation.claim_id)
        if record is None:  # pragma: no cover - verify guarantees provided
            continue
        chat_citations.append(
            ChatCitation(
                claim_id=citation.claim_id,
                ref=record.ref,
                document_slug=citation.document_slug,
                node_status=record.node_status,
            )
        )

    if chat_citations and general_clean:
        tier: Tier = "B"
        sufficient = payload.sufficient
        parts = [part for part in (grounded_clean, general_clean) if part]
        answer = "\n\n".join(parts)
        citations: tuple[ChatCitation, ...] = tuple(chat_citations)
    elif chat_citations:
        tier = "A"
        # An empty grounded section is not a grounded answer: never label the
        # INSUFFICIENT_ANSWER fallback as "Grounded" (the §c.4 tier-A edge).
        sufficient = payload.sufficient and bool(grounded_clean)
        answer = grounded_clean or INSUFFICIENT_ANSWER
        citations = tuple(chat_citations)
    elif general_clean:
        tier = "C"
        sufficient = False
        answer = general_clean
        citations = ()
    else:
        tier = "C"
        sufficient = False
        answer = INSUFFICIENT_ANSWER
        citations = ()

    if answer == INSUFFICIENT_ANSWER:
        sufficient = False

    return _AssembledAnswer(
        answer=answer,
        tier=tier,
        tier_label=tier_label_for(tier, sufficient, answer),
        sufficient=sufficient,
        citations=citations,
        unverified_removed=removed_grounded + removed_general,
        raw_sufficient=payload.sufficient,
        support=support_report,
        verified_citations=len(verified_result.citations),
        supported_citations=len(verified) if support is not None else 0,
        support_stripped=(
            len(verified_result.citations) - len(verified) if support is not None else 0
        ),
        support_unverifiable=sum(
            1 for verdict in support_report.verdicts if verdict.status is SupportStatus.UNVERIFIABLE
        ),
    )


# --- prior-citation carry-over (§b.4/§f) ---------------------------------------


def _row_value(row: object, key: str, index: int) -> object:
    return row[key] if isinstance(row, dict) else row[index]  # type: ignore[index]


def _carry_over_candidate_ids(messages: Sequence[Any]) -> list[UUID]:
    """Prior cited claim ids, newest-first, deduped, UUID-parseable only."""

    seen: set[str] = set()
    candidates: list[UUID] = []
    for message in reversed(list(messages)):
        for citation in reversed(list(getattr(message, "citations", ()) or ())):
            raw = getattr(citation, "claim_id", None)
            try:
                claim_id = UUID(str(raw))
            except (ValueError, TypeError, AttributeError):
                continue
            key = str(claim_id)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(claim_id)
    return candidates


def _fetch_carry_over_claims(
    conn: psycopg.Connection,
    project_id: UUID,
    messages: Sequence[Any],
    *,
    cap: int,
) -> list[ClaimRecord]:
    """Reserve prior-cited claims newest-first, re-checking node status now.

    Project-scoped by claim id; archived/retracted citation nodes are
    excluded by the query (existing pipeline semantics), and the document
    slug is the canonical ``pipeline.document_slug``.
    """

    if cap < 1:
        return []
    candidates = _carry_over_candidate_ids(messages)
    survivors: list[ClaimRecord] = []
    # Fetch in cap-sized batches newest-first and backfill: candidates on
    # since-archived/retracted nodes are excluded by the query, so older
    # still-active citations beyond the first batch must be able to fill
    # the reservation up to cap survivors.
    while candidates and len(survivors) < cap:
        batch, candidates = candidates[:cap], candidates[cap:]
        rows = conn.execute(
            """
            SELECT c.id, c.text, d.source_uri, cn.status
            FROM claims c
            JOIN documents d ON d.id = c.document_id AND d.project_id = c.project_id
            JOIN nodes cn ON cn.id = c.citation_node_id AND cn.project_id = c.project_id
            WHERE c.project_id = %s AND c.id = ANY(%s) AND cn.status <> ALL(%s::text[])
            """,
            (project_id, batch, list(EXCLUDED_NODE_STATUSES)),
        ).fetchall()
        by_id: dict[UUID, ClaimRecord] = {}
        for row in rows:
            claim_id = UUID(str(_row_value(row, "id", 0)))
            by_id[claim_id] = ClaimRecord(
                ref=claim_ref(claim_id),
                claim_id=claim_id,
                text=str(_row_value(row, "text", 1)),
                document_slug=document_slug(str(_row_value(row, "source_uri", 2))),
                node_status=str(_row_value(row, "status", 3)),
            )
        survivors.extend(by_id[candidate] for candidate in batch if candidate in by_id)
    return survivors[:cap]


# --- retrieval (mirrors answer_question; pipeline.py is not modified) ---------


def _retrieve_claims(
    conn: psycopg.Connection,
    project_id: UUID,
    standalone_question: str,
    *,
    embedder: Embedder,
    ann_k: int,
    fts_k: int,
    hops: int,
    cap: int,
    hub_claim_ranking: bool,
) -> list[ClaimRecord]:
    try:
        vector = embedder.embed([standalone_question])[0]
        scored_seeds = seed_node_ids_with_scores(
            conn, project_id, vector, standalone_question, ann_k=ann_k, fts_k=fts_k
        )
        seeds = [node_id for node_id, _ in scored_seeds]
        graph = k_hop_expansion(conn, project_id, seeds, hops=hops)
    except psycopg.Error as exc:
        raise QARetrievalError(f"retrieval failed: {exc}") from exc
    except (IndexError, ValueError) as exc:
        raise QARetrievalError(f"question embedding failed: {exc}") from exc

    depths: dict[UUID, int] = {node_id: 0 for node_id in seeds}
    for hit in graph:
        depths[hit.node_id] = min(depths.get(hit.node_id, hit.depth), hit.depth)
    scores: dict[UUID, float] = {node_id: 0.0 for node_id in depths}
    scores.update(dict(scored_seeds))
    try:
        claim_scores: dict[UUID, float] | None = None
        if hub_claim_ranking:
            for hub_id, score in citation_hub_scores(conn, project_id, vector).items():
                if hub_id in depths:
                    scores[hub_id] = max(scores.get(hub_id, 0.0), score)
            claim_scores = claim_text_scores(
                embedder, vector, hub_attached_claim_texts(conn, project_id)
            )
        claims, _truncated = _gather_claims_page(
            conn,
            project_id,
            depths,
            cap=cap,
            scores=scores,
            per_node_quota=DEFAULT_NODE_QUOTA,
            claim_scores=claim_scores,
            hub_quota_exempt=hub_claim_ranking,
        )
    except psycopg.Error as exc:
        raise QARetrievalError(f"claim gathering failed: {exc}") from exc
    return claims


# --- best-effort P7 hooks (§b.4 order: brief update, then G1-due check) ------


def _best_effort_brief_and_summary_proposal(
    store: Any,
    project_id: UUID,
    conversation_id: UUID,
    context: Any,
    *,
    drafter: LLMClient,
    meter: CostMeter,
) -> None:
    try:
        from wikimind.chat.brief import update_brief  # P7, Wave 2

        update_brief(store, project_id, conversation_id)
    except Exception:  # noqa: BLE001, S110 - best-effort (§b.4): never fail the turn
        pass
    try:
        turns_past_watermark = (
            sum(1 for message in context.messages if message.role == "assistant") + 1
        )
        if turns_past_watermark < SUMMARY_TRIGGER_TURNS:
            return
        pending = store.list_proposals(project_id, conversation_id, status="pending")
        if any(
            getattr(proposal, "kind", None) == "summary"
            and getattr(proposal, "status", None) == "pending"
            for proposal in pending
        ):
            return
        from wikimind.chat.promote import propose_summary  # P7, Wave 2

        propose_summary(store, project_id, conversation_id, drafter=drafter, meter=meter)
    except Exception:  # noqa: BLE001, S110 - best-effort (§b.4): never fail the turn
        pass


# --- the turn engine (§b.4) -----------------------------------------------------


def answer_turn(
    store: ConversationStore,
    conn: psycopg.Connection,
    project_id: UUID,
    conversation_id: UUID,
    user_text: str,
    *,
    embedder: Embedder,
    drafter: LLMClient,
    meter: CostMeter,
    max_turns: int = DEFAULT_CONTEXT_TURNS,
    ann_k: int = 20,
    fts_k: int = 20,
    hops: int = 1,
    claim_cap: int = DEFAULT_CLAIM_CAP,  # pipeline default 150
    hub_claim_ranking: bool = True,
    reasoning_loop: bool = False,  # frozen off for CRM-1 v1
    max_retries: int = 3,  # QA_MAX_ATTEMPTS
    support_policy: str | SupportPolicy = SupportPolicy.OFF,
    support_max_claims: int = DEFAULT_SUPPORT_MAX_CLAIMS,
    support_judge: LLMClient | None = None,
) -> ChatTurnResult:
    """Answer one conversational turn and persist it atomically (§b.4).

    Order: snapshot meter -> load context -> classify -> (rewrite) ->
    retrieve/compose -> verify -> ``append_turn`` -> best-effort brief
    update -> G1-due proposal creation -> return. Nothing is persisted on
    any failure before ``append_turn``. ``conn`` must be the same connection
    handed to the store (§b.3 connection contract).

    ``support_policy`` (P2) adds claim-support checking after citation
    verification; the library default is ``off`` so existing importers keep
    today's behaviour, while the CLI defaults to ``anchor``.
    """

    if not user_text.strip():
        raise ValueError("user_text must not be empty")
    if claim_cap < 1:
        raise ValueError("claim_cap must be positive")

    policy = resolve_policy(support_policy)
    support_checker: SupportChecker | None = None
    if policy is not SupportPolicy.OFF:
        support_checker = SupportChecker(
            conn=conn,
            project_id=project_id,
            policy=policy,
            judge=support_judge,
            max_claims=support_max_claims,
            max_retries=max_retries,
        )

    cost_before = meter.total_shadow_cost_usd
    events_before = len(meter.events)

    context = store.load_context(project_id, conversation_id, max_turns=max_turns)
    messages = context.messages
    history_for_classify: Sequence[Any] = (
        messages if messages else ((_summary_marker(),) if context.summary else ())
    )
    kind = classify_turn(user_text, history_for_classify)

    assembled: _AssembledAnswer
    stored_standalone = user_text

    if kind == "meta":
        # Conversation-only compose: no embedder, no retrieval (§0.2).
        user_message = build_chat_user_message(
            summary=context.summary,
            messages=messages,
            standalone_question=user_text,
            claims=(),
            meta=True,
        )
        payload = _compose_chat(drafter, user_message, max_retries=max_retries)
        assembled = _assemble_chat_answer(payload, (), (), meta=True)
    else:
        standalone_question = user_text
        if kind == "followup":
            rewrite = rewrite_followup(
                history=messages,
                summary=context.summary,
                text=user_text,
                drafter=drafter,
                meter=meter,
                max_retries=max_retries,
            )
            if rewrite.ambiguous:
                assert rewrite.clarifying_question is not None  # clamp guarantees
                # Clarify answers must carry zero c-refs (§c.4 invariant),
                # even if the model smuggled one into its clarifying text.
                clarify_answer, clarify_removed = _strip_shaped_refs(
                    rewrite.clarifying_question, None
                )
                if not clarify_answer:
                    clarify_answer = _FALLBACK_CLARIFYING
                assembled = _AssembledAnswer(
                    answer=clarify_answer,
                    tier="clarify",
                    tier_label=tier_label_for("clarify", False, clarify_answer),
                    sufficient=False,
                    citations=(),
                    unverified_removed=len(clarify_removed),
                    raw_sufficient=False,
                )
                stored_standalone = user_text
                return _persist_and_return(
                    store,
                    context=context,
                    project_id=project_id,
                    conversation_id=conversation_id,
                    user_text=user_text,
                    kind=kind,
                    assembled=assembled,
                    stored_standalone=stored_standalone,
                    cost_before=cost_before,
                    events_before=events_before,
                    drafter=drafter,
                    meter=meter,
                )
            standalone_question = rewrite.standalone_question
            stored_standalone = standalone_question

        reserved_cap = min(CARRY_OVER_MAX_CLAIMS, claim_cap)
        reserved = _fetch_carry_over_claims(conn, project_id, messages, cap=reserved_cap)
        # Fetch a full cap of retrieved claims, then dedup against reserved
        # and slice: duplicates of carry-overs must not waste prompt slots.
        retrieved = _retrieve_claims(
            conn,
            project_id,
            standalone_question,
            embedder=embedder,
            ann_k=ann_k,
            fts_k=fts_k,
            hops=hops,
            cap=claim_cap,
            hub_claim_ranking=hub_claim_ranking,
        )
        reserved_ids = {record.claim_id for record in reserved}
        provided = (
            list(reserved) + [record for record in retrieved if record.claim_id not in reserved_ids]
        )[:claim_cap]
        prompt_claims = [
            PromptClaim(ref=record.ref, text=record.text, document_slug=record.document_slug)
            for record in provided
        ]
        user_message = build_chat_user_message(
            summary=context.summary,
            messages=messages,
            standalone_question=standalone_question,
            claims=prompt_claims,
        )
        payload = _compose_chat(drafter, user_message, max_retries=max_retries)
        assembled = _assemble_chat_answer(payload, prompt_claims, provided, support=support_checker)

        if reasoning_loop and reasoning.needs_reasoning_pass(standalone_question):
            # Frozen off by default; mirrors answer_question's replacement
            # rule (same sufficiency, no fewer verified citations).
            refined: _AssembledAnswer | None = None
            try:
                refined_payload = _compose_chat(
                    drafter,
                    user_message + reasoning.REFINEMENT_NUDGE,
                    max_retries=max_retries,
                )
                refined = _assemble_chat_answer(
                    refined_payload, prompt_claims, provided, support=support_checker
                )
            except QAError:
                refined = None
            if (
                refined is not None
                and refined.raw_sufficient == assembled.raw_sufficient
                and len(refined.citations) >= len(assembled.citations)
            ):
                assembled = refined

    return _persist_and_return(
        store,
        context=context,
        project_id=project_id,
        conversation_id=conversation_id,
        user_text=user_text,
        kind=kind,
        assembled=assembled,
        stored_standalone=stored_standalone,
        cost_before=cost_before,
        events_before=events_before,
        drafter=drafter,
        meter=meter,
    )


def _persist_and_return(
    store: Any,
    *,
    context: Any,
    project_id: UUID,
    conversation_id: UUID,
    user_text: str,
    kind: TurnKind,
    assembled: _AssembledAnswer,
    stored_standalone: str,
    cost_before: float,
    events_before: int,
    drafter: LLMClient,
    meter: CostMeter,
) -> ChatTurnResult:
    stored_citations = tuple(
        StoredCitation(claim_id=citation.claim_id, document_slug=citation.document_slug)
        for citation in assembled.citations
    )
    user_message, assistant_message = store.append_turn(
        project_id,
        conversation_id,
        user_content=user_text,
        turn_kind=kind,
        assistant_content=assembled.answer,
        standalone_question=stored_standalone,
        tier=assembled.tier,
        sufficient=assembled.sufficient,
        citations=stored_citations,
    )
    _best_effort_brief_and_summary_proposal(
        store, project_id, conversation_id, context, drafter=drafter, meter=meter
    )
    return ChatTurnResult(
        conversation_id=conversation_id,
        user_message=user_message,
        assistant_message=assistant_message,
        answer=assembled.answer,
        standalone_question=stored_standalone,
        tier=assembled.tier,
        tier_label=assembled.tier_label,
        sufficient=assembled.sufficient,
        citations=assembled.citations,
        unverified_removed=assembled.unverified_removed,
        clarifying=assembled.tier == "clarify",
        shadow_cost_usd=round(meter.total_shadow_cost_usd - cost_before, 12),
        ledger_events=len(meter.events) - events_before,
        support=assembled.support,
        verified_citations=assembled.verified_citations,
        supported_citations=assembled.supported_citations,
        support_stripped=assembled.support_stripped,
        support_unverifiable=assembled.support_unverifiable,
    )
