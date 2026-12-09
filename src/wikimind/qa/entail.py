"""Answer-time claim-support checking: citation *support*, not just identity.

``verify_citations`` proves a displayed citation maps to a claim that was
actually supplied to the model (Ruling 21). It does not prove the claim
supports the sentence the citation is attached to. This module adds that
second check in two layers:

* **anchor** (deterministic, free): the claim's stored ``anchor_quote`` must be
  contained in its source channel text after the parse normalization
  (``wikimind.parse.ids.normalize_text``), and a cheap lexical-overlap guard
  between the sentence and the claim may downgrade the pair to
  ``UNVERIFIABLE``. This is M3a re-checked at answer time.
* **judge** (metered, opt-in): the pinned non-Gemini judge is asked whether the
  claim entails the sentence (``qa-entail-v1``, call site ``qa.entail``).

Support can only remove or downgrade a citation that verification already
accepted; it never adds one (Ruling 21). The check is fail-closed: anything
that cannot be checked -- missing evidence, a judge rate limit or transport
error, an exhausted per-answer cap -- is ``UNVERIFIABLE``, never ``SUPPORTED``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

import psycopg
from pydantic import ValidationError

from ..llm.errors import WikiMindLLMError
from ..llm.protocols import LLMClient
from ..parse.ids import normalize_text
from .prompts import (
    CALL_SITE_ENTAIL,
    ENTAIL_PROMPT_VERSION,
    QA_ENTAIL_PROMPT,
    EntailPayload,
    build_entail_user_message,
)

# A sentence whose content tokens are less than this fraction covered by the
# claim is not lexically connected enough to trust an otherwise-valid anchor;
# it is downgraded to UNVERIFIABLE. Chosen conservatively: the guard may only
# remove support, and the Lane 14 calibration in qa-entail-evidence/ reports
# its effect. 0.25 keeps a short sentence citing a long claim connected while
# catching a citation attached to an unrelated sentence.
LEXICAL_OVERLAP_THRESHOLD = 0.25

# Bounds the number of judge calls per answer. Anchor checks are free and are
# never capped; only the metered judge layer is.
DEFAULT_SUPPORT_MAX_CLAIMS = 8


class SupportStatus(StrEnum):
    """Outcome of checking one verified citation."""

    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNVERIFIABLE = "unverifiable"


class SupportPolicy(StrEnum):
    """How much support checking an answer path performs."""

    OFF = "off"
    ANCHOR = "anchor"
    JUDGE = "judge"


def resolve_policy(value: str | SupportPolicy | None) -> SupportPolicy:
    """Coerce a CLI/library value to a policy; unknown values are an error."""

    if value is None:
        return SupportPolicy.OFF
    try:
        return SupportPolicy(value)
    except ValueError as exc:
        allowed = ", ".join(policy.value for policy in SupportPolicy)
        raise ValueError(f"support policy {value!r} must be one of: {allowed}") from exc


# --- deterministic layer ------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "might",
        "more",
        "most",
        "must",
        "no",
        "not",
        "of",
        "on",
        "one",
        "only",
        "or",
        "other",
        "our",
        "out",
        "over",
        "same",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "two",
        "under",
        "up",
        "use",
        "used",
        "using",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
        "would",
    }
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_BRACKET_CONTENT_RE = re.compile(r"\[([^\]]*)\]")
_REF_SHAPE_RE = re.compile(r"c-[0-9a-fA-F]{4,}")


def content_tokens(text: str) -> frozenset[str]:
    """Lowercased alphanumeric content tokens, stopwords removed."""

    return frozenset(
        token
        for token in _TOKEN_RE.findall(text.casefold())
        if token not in _STOPWORDS and (len(token) > 1 or token.isdigit())
    )


def lexical_overlap(sentence: str, claim_text: str) -> float:
    """Fraction of the sentence's content tokens present in the claim.

    A sentence with no content tokens scores 1.0: there is nothing the claim
    could fail to cover. Callers that need support semantics use
    :func:`sentence_overlap`, which strips citation refs first.
    """

    sentence_tokens = content_tokens(sentence)
    if not sentence_tokens:
        return 1.0
    return len(sentence_tokens & content_tokens(claim_text)) / len(sentence_tokens)


def sentence_overlap(sentence: str, claim_text: str) -> float:
    """Lexical overlap after removing citation refs (the guard's input).

    The ref itself is not evidence, so ``[c-1234abcd]`` never counts toward the
    sentence's coverage by the claim.
    """

    return lexical_overlap(_REF_SHAPE_RE.sub(" ", sentence), claim_text)


def split_sentences(text: str) -> tuple[str, ...]:
    """Cheap sentence split on terminal punctuation followed by whitespace."""

    stripped = text.strip()
    if not stripped:
        return ()
    sentences = tuple(part.strip() for part in _SENTENCE_SPLIT_RE.split(stripped) if part.strip())
    return sentences or (stripped,)


def _normalize_ref(ref: str) -> str:
    return ref.strip().lower().removeprefix("c-")


def sentences_for_ref(answer: str, ref: str) -> tuple[str, ...]:
    """Sentences in ``answer`` that cite ``ref`` (exact or unique-prefix shape).

    The model may cite a shorter prefix (``c-1234``) of the supplied ref; the
    same starts-with rule as ``verify.map_cited_id`` applies here.
    """

    key = _normalize_ref(ref)
    if not key:
        return ()
    matched: list[str] = []
    for sentence in split_sentences(answer):
        # Scan every ref inside every bracket, so a multi-ref bracket such as
        # [c-aaaa1111, c-bbbb2222] attributes both citations to the sentence.
        tokens = [
            token
            for content in _BRACKET_CONTENT_RE.findall(sentence)
            for token in _REF_SHAPE_RE.findall(content)
        ]
        for token in tokens:
            normalized = _normalize_ref(token)
            if normalized and (key == normalized or key.startswith(normalized)):
                matched.append(sentence)
                break
    return tuple(matched)


def anchor_contained(anchor_quote: str, channel_text: str) -> bool:
    """Whether the anchor quote survives in the channel text after normalization.

    Uses the parse layer's own normalization (NFC + whitespace collapse), so
    the answer-time check agrees with how the anchor was stored.
    """

    if not anchor_quote.strip() or not channel_text.strip():
        return False
    return normalize_text(anchor_quote) in normalize_text(channel_text)


@dataclass(frozen=True, slots=True)
class ClaimEvidence:
    """The stored anchor quote and source channel text for one claim."""

    claim_id: UUID
    anchor_quote: str
    channel_text: str


def _row_value(row: object, key: str, index: int) -> object:
    return row[key] if isinstance(row, dict) else row[index]  # type: ignore[index]


def load_claim_evidence(
    conn: psycopg.Connection,
    project_id: UUID,
    claim_ids: Sequence[UUID],
) -> dict[UUID, ClaimEvidence]:
    """Read anchor quotes and channel text for claims, project-scoped."""

    wanted = sorted(set(claim_ids))
    if not wanted:
        return {}
    rows = conn.execute(
        """
        SELECT c.id AS claim_id, c.anchor_quote, ch.raw_text
        FROM claims c
        LEFT JOIN channels ch
          ON ch.id = c.channel_id
         AND ch.document_id = c.document_id
         AND ch.project_id = c.project_id
        WHERE c.project_id = %s AND c.id = ANY(%s)
        """,
        (project_id, wanted),
    ).fetchall()
    evidence: dict[UUID, ClaimEvidence] = {}
    for row in rows:
        claim_id = UUID(str(_row_value(row, "claim_id", 0)))
        anchor_quote = str(_row_value(row, "anchor_quote", 1) or "")
        channel_text = str(_row_value(row, "raw_text", 2) or "")
        evidence[claim_id] = ClaimEvidence(
            claim_id=claim_id,
            anchor_quote=anchor_quote,
            channel_text=channel_text,
        )
    return evidence


# --- result model -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SupportTarget:
    """One verified citation to check: short ref, canonical id, claim text."""

    ref: str
    claim_id: str  # canonical full UUID string (Ruling 22)
    text: str


@dataclass(frozen=True, slots=True)
class SupportVerdict:
    """The support decision for one verified citation."""

    ref: str
    claim_id: str
    status: SupportStatus
    layer: str  # "anchor" | "judge"
    reason: str = ""


@dataclass(frozen=True, slots=True)
class SupportReport:
    """All support verdicts for one answer plus the judge-call count."""

    verdicts: tuple[SupportVerdict, ...] = ()
    judge_calls: int = 0

    @property
    def supported_claim_ids(self) -> frozenset[str]:
        return frozenset(
            verdict.claim_id
            for verdict in self.verdicts
            if verdict.status is SupportStatus.SUPPORTED
        )

    @property
    def stripped_refs(self) -> tuple[str, ...]:
        """Refs that may not be displayed: anything not SUPPORTED."""

        return tuple(
            verdict.ref
            for verdict in self.verdicts
            if verdict.status is not SupportStatus.SUPPORTED
        )

    def counts(self) -> dict[str, int]:
        counts = {
            "verified": len(self.verdicts),
            "supported": 0,
            "unsupported": 0,
            "unverifiable": 0,
            "stripped": 0,
            "judge_calls": self.judge_calls,
        }
        for verdict in self.verdicts:
            counts[verdict.status.value] += 1
        counts["stripped"] = counts["verified"] - counts["supported"]
        return counts


# --- evaluation ---------------------------------------------------------------

# Severity order for combining per-sentence verdicts: a citation is only as
# trustworthy as the worst sentence that cites it.
_STATUS_SEVERITY = {
    SupportStatus.SUPPORTED: 0,
    SupportStatus.UNVERIFIABLE: 1,
    SupportStatus.UNSUPPORTED: 2,
}


def _anchor_verdict(
    target: SupportTarget,
    sentence: str,
    evidence: ClaimEvidence | None,
    *,
    overlap_threshold: float,
) -> SupportVerdict:
    if evidence is None:
        return SupportVerdict(
            target.ref,
            target.claim_id,
            SupportStatus.UNVERIFIABLE,
            "anchor",
            "no stored anchor evidence for claim",
        )
    if not anchor_contained(evidence.anchor_quote, evidence.channel_text):
        return SupportVerdict(
            target.ref,
            target.claim_id,
            SupportStatus.UNSUPPORTED,
            "anchor",
            "anchor quote not contained in source channel",
        )
    # The citation ref itself is not evidence: strip ref-shaped tokens before
    # measuring how much of the sentence the claim's own wording covers.
    cleaned = _REF_SHAPE_RE.sub(" ", sentence)
    if not content_tokens(cleaned):
        return SupportVerdict(
            target.ref,
            target.claim_id,
            SupportStatus.UNVERIFIABLE,
            "anchor",
            "sentence has no checkable content",
        )
    overlap = lexical_overlap(cleaned, target.text)
    if overlap < overlap_threshold:
        return SupportVerdict(
            target.ref,
            target.claim_id,
            SupportStatus.UNVERIFIABLE,
            "anchor",
            f"lexical overlap {overlap:.2f} below {overlap_threshold:.2f}",
        )
    return SupportVerdict(
        target.ref,
        target.claim_id,
        SupportStatus.SUPPORTED,
        "anchor",
        f"anchor valid; lexical overlap {overlap:.2f}",
    )


def _worst(verdicts: Sequence[SupportVerdict]) -> SupportVerdict:
    return max(verdicts, key=lambda verdict: _STATUS_SEVERITY[verdict.status])


def _judge_verdict(
    judge: LLMClient,
    target: SupportTarget,
    *,
    sentence: str,
    anchor_quote: str,
    max_retries: int,
) -> SupportVerdict:
    try:
        result = judge.complete(
            system=QA_ENTAIL_PROMPT,
            user=build_entail_user_message(
                sentence=sentence,
                claim_text=target.text,
                anchor_quote=anchor_quote,
            ),
            response_schema=EntailPayload,
            call_site=CALL_SITE_ENTAIL,
            max_retries=max_retries,
            meta={"arm": "qa", "prompt_version": ENTAIL_PROMPT_VERSION},
        )
        payload = EntailPayload.model_validate(result.json)
    except (WikiMindLLMError, ValidationError, TypeError, ValueError) as exc:
        # Fail closed: a rate limit, transport error, or malformed judge
        # output is never support.
        return SupportVerdict(
            target.ref,
            target.claim_id,
            SupportStatus.UNVERIFIABLE,
            "judge",
            f"judge unavailable: {type(exc).__name__}",
        )
    status = SupportStatus.SUPPORTED if payload.supported else SupportStatus.UNSUPPORTED
    return SupportVerdict(target.ref, target.claim_id, status, "judge", payload.reason[:300])


def check_support(
    targets: Sequence[SupportTarget],
    *,
    answer: str,
    evidence: Mapping[UUID, ClaimEvidence],
    policy: SupportPolicy,
    judge: LLMClient | None = None,
    max_claims: int = DEFAULT_SUPPORT_MAX_CLAIMS,
    overlap_threshold: float = LEXICAL_OVERLAP_THRESHOLD,
    max_retries: int = 3,
) -> SupportReport:
    """Evaluate support for already-verified citations.

    Pure with respect to the database: ``evidence`` is supplied by the caller
    (``load_claim_evidence`` in :class:`SupportChecker`), which keeps the
    decision logic unit-testable with fakes.
    """

    if policy is SupportPolicy.OFF or not targets:
        return SupportReport()
    if policy is SupportPolicy.JUDGE and judge is None:
        raise ValueError("judge support policy requires a judge client")
    if max_claims < 1:
        raise ValueError("max_claims must be positive")

    verdicts: list[SupportVerdict] = []
    judge_calls = 0
    for target in targets:
        try:
            claim_uuid: UUID | None = UUID(target.claim_id)
        except (ValueError, TypeError, AttributeError):
            claim_uuid = None
        claim_evidence = evidence.get(claim_uuid) if claim_uuid is not None else None
        sentences = sentences_for_ref(answer, target.ref) or ((answer.strip() or " "),)

        anchor_verdicts = [
            _anchor_verdict(target, sentence, claim_evidence, overlap_threshold=overlap_threshold)
            for sentence in sentences
        ]
        anchor = _worst(anchor_verdicts)
        if policy is SupportPolicy.ANCHOR or anchor.status is not SupportStatus.SUPPORTED:
            verdicts.append(anchor)
            continue

        if judge_calls >= max_claims:
            verdicts.append(
                SupportVerdict(
                    target.ref,
                    target.claim_id,
                    SupportStatus.UNVERIFIABLE,
                    "judge",
                    f"support claim cap ({max_claims}) reached",
                )
            )
            continue
        judge_calls += 1
        assert judge is not None  # checked above
        verdicts.append(
            _judge_verdict(
                judge,
                target,
                sentence=" ".join(sentences),
                anchor_quote=claim_evidence.anchor_quote if claim_evidence else "",
                max_retries=max_retries,
            )
        )
    return SupportReport(tuple(verdicts), judge_calls)


@dataclass(frozen=True, slots=True)
class SupportChecker:
    """DB-backed support checker shared by the qa-v0 and qa-v1 answer paths."""

    conn: psycopg.Connection
    project_id: UUID
    policy: SupportPolicy = SupportPolicy.ANCHOR
    judge: LLMClient | None = None
    max_claims: int = DEFAULT_SUPPORT_MAX_CLAIMS
    overlap_threshold: float = LEXICAL_OVERLAP_THRESHOLD
    max_retries: int = 3

    def check(self, *, answer: str, targets: Sequence[SupportTarget]) -> SupportReport:
        if self.policy is SupportPolicy.OFF or not targets:
            return SupportReport()
        claim_ids: list[UUID] = []
        for target in targets:
            try:
                claim_ids.append(UUID(target.claim_id))
            except (ValueError, TypeError, AttributeError):
                continue
        evidence = load_claim_evidence(self.conn, self.project_id, claim_ids)
        return check_support(
            targets,
            answer=answer,
            evidence=evidence,
            policy=self.policy,
            judge=self.judge,
            max_claims=self.max_claims,
            overlap_threshold=self.overlap_threshold,
            max_retries=self.max_retries,
        )
