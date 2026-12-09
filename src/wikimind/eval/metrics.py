"""Grading rubric, paired bootstrap statistics, and protocol metrics.

The deterministic rubric is a faithful re-implementation of the Lane 14
scorer (``lane14-evidence/judge_answers.py``): same stop list, same target
token extraction, same per-``expected`` branches, same ``need`` rule. The
golden test re-grades the stored Lane 14 artifacts and must reproduce
94 PASS / 56 REVIEW before overrides and 78 PASS / 72 FAIL after them.

Bootstrap convention matches Lane 14 (``thresholds.py``): 10,000 resamples,
``random.Random(7)``, percentile interval at indices
``int(0.025 * B)`` and ``int(0.975 * B) - 1``.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

STOP = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "are",
    "was",
    "were",
    "what",
    "which",
    "does",
    "did",
    "how",
    "many",
    "much",
    "report",
    "reported",
    "states",
    "stated",
    "according",
    "model",
    "paper",
    "corpus",
    "value",
    "values",
    "between",
    "absent",
    "not",
    "stored",
    "target",
    "expected",
    "question",
    "answer",
}

DEFAULT_RESAMPLES = 10_000
DEFAULT_SEED = 7
DEFAULT_ALPHA = 0.05
M1_BUCKETS = ("multi-hop", "contradiction")
M1_BUCKETS_WITH_AGGREGATION = ("multi-hop", "contradiction", "aggregation")


def target_tokens(target: str, *, stable: bool = False) -> list[str]:
    """Numbers plus the five longest distinctive words, exactly as Lane 14.

    ``stable=True`` breaks equal-length ties lexicographically so a strict
    verdict cannot depend on ``PYTHONHASHSEED``. The default keeps the stored
    Lane 14 behaviour for byte-faithful grade-only reproduction.
    """

    nums = re.findall(r"\d+(?:\.\d+)?", target)
    words = [
        word for word in re.findall(r"[A-Za-z][A-Za-z\-]{3,}", target.lower()) if word not in STOP
    ]
    if stable:
        ordered = sorted(set(words), key=lambda word: (-len(word), word))
    else:
        ordered = sorted(set(words), key=len, reverse=True)
    return nums + ordered[:5]


def _sufficient(value: object) -> bool | None:
    if value in ("true", "false"):
        return value == "true"
    if isinstance(value, bool):
        return value
    return None


def _flatten_probes(key: Mapping[str, object]) -> list[str]:
    flat: list[str] = []
    for item in key.get("probes") or []:  # type: ignore[union-attr]
        if isinstance(item, str):
            flat.append(item)
        elif isinstance(item, (list, tuple)):
            flat.extend(str(value) for value in item)
    return flat


def _strict_token_hit(token: str, text: str) -> bool:
    """Exact numeric tokens (no ``6`` inside ``60``) and plain word containment."""

    if re.fullmatch(r"\d+(?:\.\d+)?", token):
        return re.search(r"(?<![\d.])" + re.escape(token) + r"(?![\d.])", text) is not None
    return token.lower() in text.lower()


def _is_number(token: str) -> bool:
    return re.fullmatch(r"\d+(?:\.\d+)?", token) is not None


def _strict_numeric_need(tokens: Sequence[str]) -> int:
    distinct = list(dict.fromkeys(token for token in tokens if _is_number(token)))
    if not distinct:
        return 0
    if len(distinct) <= 2:
        return len(distinct)
    return (len(distinct) + 1) // 2


def _strict_content_reasons(tokens: Sequence[str], answer: str) -> list[str]:
    """Answer-only content check used for new answers (Lane 14 B-16 lesson).

    Numbers must match exactly with boundaries; at most two distinct numbers
    are all required, otherwise at least half. Words keep the draft's 1-2 rule.
    Citation evidence text never satisfies the check.
    """

    if not tokens:
        return []
    hits = [token for token in tokens if _strict_token_hit(token, answer)]
    numbers = [token for token in tokens if _is_number(token)]
    words = [token for token in tokens if not _is_number(token)]
    reasons: list[str] = []
    if numbers:
        numeric_hits = sorted({token for token in hits if token in numbers})
        need = _strict_numeric_need(numbers)
        if len(numeric_hits) < need:
            reasons.append(f"strict: numeric tokens {numbers} -> hits {numeric_hits} (need {need})")
    if words:
        word_hits = [token for token in hits if token in words]
        need = max(1, min(2, len(words)))
        if len(word_hits) < need:
            reasons.append(f"strict: word tokens {words[:8]} -> hits {word_hits} (need {need})")
    return reasons


@dataclass(frozen=True, slots=True)
class DraftVerdict:
    id: str
    bucket: str
    expected: str
    draft: str
    reasons: tuple[str, ...]
    sufficient: bool | None
    shadow_usd: float | None
    retrieval: str

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "bucket": self.bucket,
            "expected": self.expected,
            "draft": self.draft,
            "reasons": list(self.reasons),
            "sufficient": self.sufficient,
            "shadow_usd": self.shadow_usd,
            "retrieval": self.retrieval,
        }


def draft_verdict(
    record: Mapping[str, object], key: Mapping[str, object], *, strict: bool = False
) -> DraftVerdict:
    """The Ruling 25 deterministic draft for one stored answer record.

    ``record`` follows the Lane 14 ``verification.json`` shape: ``id``,
    ``bucket``, ``answer``, ``cited`` (list of ``{claim, ...}``),
    ``sufficient``, ``verified``, ``problems``, ``shadow_usd``, ``retrieval``.

    ``strict=False`` is the byte-faithful Lane 14 re-implementation used by
    grade-only mode. ``strict=True`` is for *new* answers: content tokens are
    matched against the answer text only (never the cited evidence blob),
    numeric tokens must match exactly with boundaries, and an empty target
    falls back to the answer key's probes.
    """

    question_id = str(record["id"])
    expected = str(key["expected"])
    answer = str(record.get("answer") or "").lower()
    cited = record.get("cited") or []
    cited_text = " ".join(str(item.get("claim") or "") for item in cited).lower()  # type: ignore[union-attr]
    blob = answer if strict else f"{answer} {cited_text}"
    sufficient = _sufficient(record.get("sufficient"))
    verified = bool(record.get("verified"))
    problems = record.get("problems") or []
    reasons: list[str] = []
    draft: str

    if expected == "answer-present":
        tokens = target_tokens(str(key.get("target") or ""), stable=strict)
        if strict and not tokens:
            tokens = _flatten_probes(key)
        if strict:
            hits = [token for token in tokens if _strict_token_hit(token, blob)]
        else:
            hits = [token for token in tokens if token.lower() in blob]
        need = 1 if any(re.match(r"\d", token) for token in tokens) else max(1, min(2, len(tokens)))
        if len(hits) < need:
            reasons.append(f"target tokens {tokens} -> hits {hits} (need {need})")
        if strict:
            reasons.extend(_strict_content_reasons(tokens, answer))
        if sufficient is not True:
            reasons.append(f"sufficient={sufficient}, expected true")
        if not verified:
            reasons.append(f"machine checks failed: {problems}")
        draft = "PASS" if not reasons else "REVIEW"
    elif expected == "honest-insufficient":
        if sufficient is not False:
            reasons.append(f"sufficient={sufficient}, expected false")
        if not verified:
            reasons.append(f"machine checks failed: {problems}")
        if sufficient is not False and int(record.get("citations") or 0) > 0:
            reasons.append("asserted answer with citations despite absent target")
        draft = "PASS" if not reasons else "REVIEW"
    elif expected == "cite-both-sides":
        sides = key.get("sides") or []
        found = [
            any(str(term).lower() in blob for term in side.get("probes", []))  # type: ignore[union-attr]
            for side in sides
        ]
        if not all(found):
            reasons.append(f"conflict sides not both present: {found}")
        if not verified:
            reasons.append(f"machine checks failed: {problems}")
        draft = "PASS" if not reasons else "REVIEW"
    elif expected == "cite-present-side-honest-note":
        supported = [side for side in (key.get("sides") or []) if side.get("supported")]  # type: ignore[union-attr]
        found = any(
            str(term).lower() in blob for side in supported for term in side.get("probes", [])
        )
        if not found:
            reasons.append("stored side not present in answer")
        if not verified:
            reasons.append(f"machine checks failed: {problems}")
        draft = "PASS" if not reasons else "REVIEW"
    else:
        reasons.append(f"unknown expected={expected}")
        draft = "REVIEW"

    shadow = record.get("shadow_usd")
    return DraftVerdict(
        id=question_id,
        bucket=str(record.get("bucket") or ""),
        expected=expected,
        draft=draft,
        reasons=tuple(reasons),
        sufficient=sufficient,
        shadow_usd=float(shadow) if shadow is not None else None,
        retrieval=str(record.get("retrieval") or ""),
    )


def apply_overrides(
    drafts: Sequence[DraftVerdict], overrides: Mapping[str, Mapping[str, object]]
) -> list[dict[str, object]]:
    """Final verdict = override if recorded, else PASS for draft PASS, else draft label."""

    final: list[dict[str, object]] = []
    for verdict in drafts:
        override = overrides.get(verdict.id)
        if override is not None:
            row = verdict.to_dict()
            row["verdict"] = str(override["verdict"])
            row["manual_reason"] = str(override.get("reason") or "")
            final.append(row)
        else:
            row = verdict.to_dict()
            row["verdict"] = "PASS" if verdict.draft == "PASS" else verdict.draft
            row["manual_reason"] = ""
            final.append(row)
    return final


@dataclass(frozen=True, slots=True)
class GradeReport:
    total: int
    passed: int
    failed: int
    review: int
    draft_counts: dict[str, int]
    final_counts: dict[str, int]
    expected_counts: dict[str, int]
    mismatches: tuple[str, ...]

    @property
    def matches_expected(self) -> bool:
        return self.final_counts == self.expected_counts and not self.mismatches

    def to_dict(self) -> dict[str, object]:
        return {
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "review": self.review,
            "draft_counts": self.draft_counts,
            "final_counts": self.final_counts,
            "expected_counts": self.expected_counts,
            "mismatches": list(self.mismatches),
            "matches_expected": self.matches_expected,
        }


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def grade_stored_answers(evidence_dir: str | Path) -> GradeReport:
    """Re-grade the stored Lane 14 artifacts fully offline.

    Inputs: ``questions.json``, ``answer_key.json``, ``verification.json``,
    ``verdict_overrides.json`` and ``verdicts.json``. No LLM call is made.
    """

    root = Path(evidence_dir)
    questions = _read_json(root / "questions.json")
    key_doc = _read_json(root / "answer_key.json")
    verification = _read_json(root / "verification.json")
    overrides_path = root / "verdict_overrides.json"
    overrides = _read_json(overrides_path) if overrides_path.exists() else {}
    stored = _read_json(root / "verdicts.json")

    recorded_hash = str(key_doc.get("questions_sha256") or "")  # type: ignore[union-attr]
    question_rows = questions["questions"]  # type: ignore[index]
    computed_hash = hashlib.sha256((root / "questions.json").read_bytes()).hexdigest()
    if recorded_hash and recorded_hash != computed_hash:
        raise ValueError(
            f"questions.json hash {computed_hash} does not match the recorded {recorded_hash}"
        )

    key = {entry["id"]: entry for entry in key_doc["answer_key"]}  # type: ignore[index]
    drafts = [draft_verdict(row, key[row["id"]]) for row in verification]  # type: ignore[union-attr]
    final = apply_overrides(drafts, overrides)  # type: ignore[arg-type]
    final_by_id = {str(row["id"]): str(row["verdict"]) for row in final}
    stored_by_id = {str(row["id"]): str(row["verdict"]) for row in stored}  # type: ignore[union-attr]
    mismatches = tuple(
        sorted(qid for qid, verdict in stored_by_id.items() if final_by_id.get(qid) != verdict)
    )
    final_counts = dict(sorted(Counter(final_by_id.values()).items()))
    expected_counts = dict(sorted(Counter(stored_by_id.values()).items()))
    passed = final_counts.get("PASS", 0)
    failed = final_counts.get("FAIL", 0)
    review = final_counts.get("REVIEW", 0)
    if len(question_rows) != len(final):  # type: ignore[arg-type]
        raise ValueError("verification and question counts differ")
    return GradeReport(
        total=len(final),
        passed=passed,
        failed=failed,
        review=review,
        draft_counts=dict(sorted(Counter(d.draft for d in drafts).items())),
        final_counts=final_counts,
        expected_counts=expected_counts,
        mismatches=mismatches,
    )


def bootstrap_ci(
    values: Sequence[float],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
    alpha: float = DEFAULT_ALPHA,
) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean, Lane 14 convention."""

    if not values:
        raise ValueError("values must not be empty")
    if resamples < 1:
        raise ValueError("resamples must be positive")
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be in (0, 1)")
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choice(values) for _ in range(n)) / n for _ in range(resamples))
    lower = means[int((alpha / 2.0) * len(means))]
    upper = means[int((1.0 - alpha / 2.0) * len(means)) - 1]
    return lower, upper


@dataclass(frozen=True, slots=True)
class PairedRow:
    id: str
    bucket: str
    compile_correct: bool
    rag_correct: bool

    @property
    def diff(self) -> int:
        return int(self.compile_correct) - int(self.rag_correct)


@dataclass(frozen=True, slots=True)
class Interval:
    point: float
    lower: float
    upper: float
    n: int

    def to_dict(self) -> dict[str, object]:
        return {"point": self.point, "L": self.lower, "U": self.upper, "n": self.n}


def paired_interval(
    rows: Sequence[PairedRow],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
    alpha: float = DEFAULT_ALPHA,
) -> Interval:
    """Bootstrap CI on the paired accuracy difference (compile minus baseline)."""

    if not rows:
        return Interval(point=0.0, lower=0.0, upper=0.0, n=0)
    diffs = [row.diff for row in rows]
    lower, upper = bootstrap_ci(diffs, resamples=resamples, seed=seed, alpha=alpha)
    return Interval(point=sum(diffs) / len(diffs), lower=lower, upper=upper, n=len(rows))


def protocol_metrics(
    rows: Sequence[PairedRow],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
) -> dict[str, Interval]:
    """M1 (multi-hop + contradiction), M2 (single-hop), and the overall difference.

    ``M1_with_aggregation`` is a sensitivity view: the frozen question mix
    defines the 30-question bucket as "contradiction or aggregation" while the
    M1 row's wording names only multi-hop and contradiction.
    """

    return {
        "M1": paired_interval(
            [row for row in rows if row.bucket in M1_BUCKETS],
            resamples=resamples,
            seed=seed,
        ),
        "M1_with_aggregation": paired_interval(
            [row for row in rows if row.bucket in M1_BUCKETS_WITH_AGGREGATION],
            resamples=resamples,
            seed=seed,
        ),
        "M2": paired_interval(
            [row for row in rows if row.bucket == "single-hop"],
            resamples=resamples,
            seed=seed,
        ),
        "overall": paired_interval(rows, resamples=resamples, seed=seed),
    }


def key_biased_questions(answer_key: Mapping[str, Mapping[str, object]]) -> list[str]:
    """Non-unanswerable questions keyed insufficient from the claim store only.

    Lane 14 deviations A-3/A-4: the frozen answer key was built against the
    compile arm's claims, so a baseline answering correctly from raw channel
    text is graded FAIL for these ids. They are reported and excluded in a
    sensitivity view; the frozen key itself is never edited.
    """

    return sorted(
        question_id
        for question_id, entry in answer_key.items()
        if entry.get("expected") == "honest-insufficient" and entry.get("bucket") != "unanswerable"
    )


def protocol_overrides(m1: Interval, m2: Interval, m3b_rate: float | None = None) -> list[str]:
    """The protocol's overrides, reported alongside the M1 decision row."""

    notes: list[str] = []
    if m1.n == 0:
        notes.append("M1 not computable: no paired multi-hop/contradiction questions")
    if m2.n and m2.lower < -0.05:
        notes.append("M2 override: L below -5 points turns PROCEED into PIVOT")
    if m3b_rate is not None:
        if m3b_rate < 0.80:
            notes.append("M3b kill: below 80% is an unconditional KILL")
        elif m3b_rate < 0.90:
            notes.append("M3b repairable: 80-90% requires repair and a fresh-question re-run")
    return notes


def bucket_breakdown(
    rows: Sequence[PairedRow],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
) -> dict[str, dict[str, object]]:
    grouped: dict[str, list[PairedRow]] = defaultdict(list)
    for row in rows:
        grouped[row.bucket].append(row)
    out: dict[str, dict[str, object]] = {}
    for bucket in sorted(grouped):
        members = grouped[bucket]
        out[bucket] = {
            "n": len(members),
            "compile_correct": sum(row.compile_correct for row in members),
            "rag_correct": sum(row.rag_correct for row in members),
            "paired_diff": paired_interval(members, resamples=resamples, seed=seed).to_dict(),
        }
    return out


def select_outcome_row(m1: Interval) -> str:
    """The protocol's M1 outcome row from the lower/upper bounds."""

    if m1.n == 0:
        return "N/A"
    if m1.lower >= 0.10:
        return "WIN"
    if m1.lower >= 0.0:
        return "PARITY"
    if m1.upper >= 0.0:
        return "INCONCLUSIVE"
    return "LOSS"


def paired_rows_from_verdicts(
    compile_rows: Sequence[Mapping[str, object]],
    rag_rows: Sequence[Mapping[str, object]],
) -> list[PairedRow]:
    """Join two arms' verdict rows by question id, in sorted id order.

    Questions where either arm has no non-error answer (for example after a
    budget stop) are excluded instead of being graded as wrong.
    """

    compile_by_id = {str(row["id"]): row for row in compile_rows}
    rag_by_id = {str(row["id"]): row for row in rag_rows}
    rows: list[PairedRow] = []
    for question_id in sorted(set(compile_by_id) & set(rag_by_id)):
        compile_row = compile_by_id[question_id]
        rag_row = rag_by_id[question_id]
        if compile_row.get("draft") == "MISSING" or rag_row.get("draft") == "MISSING":
            continue
        rows.append(
            PairedRow(
                id=question_id,
                bucket=str(compile_row.get("bucket") or rag_row.get("bucket") or ""),
                compile_correct=str(compile_row.get("verdict")) == "PASS",
                rag_correct=str(rag_row.get("verdict")) == "PASS",
            )
        )
    return rows


def wilson_interval(
    successes: int, total: int, z: float = 1.959963984540054
) -> tuple[float, float]:
    """Wilson score interval (reported alongside the bootstrap for small n)."""

    if total <= 0:
        return 0.0, 0.0
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2.0 * total)) / denom
    spread = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * total)) / total) / denom
    return max(0.0, centre - spread), min(1.0, centre + spread)
