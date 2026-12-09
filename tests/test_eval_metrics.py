"""Grading rubric fidelity and paired-bootstrap statistics."""

from __future__ import annotations

import random

import pytest

from wikimind.eval.harness import DEFAULT_LANE14_DIR
from wikimind.eval.metrics import (
    Interval,
    PairedRow,
    apply_overrides,
    bootstrap_ci,
    bucket_breakdown,
    draft_verdict,
    grade_stored_answers,
    paired_interval,
    paired_rows_from_verdicts,
    protocol_metrics,
    select_outcome_row,
    target_tokens,
    wilson_interval,
)


def _record(**overrides):
    base = {
        "id": "S001",
        "bucket": "single-hop",
        "answer": "",
        "cited": [],
        "sufficient": "true",
        "verified": True,
        "problems": [],
        "shadow_usd": 0.001,
        "retrieval": "20 seeds",
        "citations": 0,
    }
    base.update(overrides)
    return base


def _key(**overrides):
    base = {"id": "S001", "expected": "answer-present", "target": "Transformer architecture"}
    base.update(overrides)
    return base


def test_grade_only_reproduces_lane14_exactly() -> None:
    report = grade_stored_answers(DEFAULT_LANE14_DIR)
    assert report.total == 150
    assert report.draft_counts == {"PASS": 94, "REVIEW": 56}
    assert report.final_counts == {"FAIL": 72, "PASS": 78}
    assert report.expected_counts == {"FAIL": 72, "PASS": 78}
    assert report.mismatches == ()
    assert report.matches_expected
    assert report.passed == 78
    assert report.failed == 72


def test_target_tokens_matches_lane14_extraction() -> None:
    assert target_numbers() == ["18.4"]
    assert target_tokens("Transformer; recurrence and convolutions")[:3] == [
        "convolutions",
        "transformer",
        "recurrence",
    ]
    # The stop list drops generic words; digits are always kept.
    assert target_tokens("8 GPUs") == ["8", "gpus"]


def test_stable_target_tokens_are_hash_independent() -> None:
    target = "aaaa bbbb cccc dddd eeee ffff"
    assert target_tokens(target, stable=True) == [
        "aaaa",
        "bbbb",
        "cccc",
        "dddd",
        "eeee",
    ]


def test_strict_verdict_is_seed_independent() -> None:
    key = _key(target="aaaa bbbb cccc dddd eeee ffff")
    record = _record(answer="only eeee appears")
    assert draft_verdict(record, key, strict=True).draft == "REVIEW"


def target_numbers() -> list[str]:
    return [token for token in target_tokens("18.4 BLEU score") if token[0].isdigit()]


def test_answer_present_branch():
    key = _key(target="Transformer architecture")
    passing = draft_verdict(_record(answer="The Transformer architecture is proposed."), key)
    assert passing.draft == "PASS"
    failing = draft_verdict(_record(answer="Only the Transformer."), key)
    assert failing.draft == "REVIEW"
    assert any("target tokens" in reason for reason in failing.reasons)
    insufficient = draft_verdict(
        _record(answer="The Transformer architecture is proposed.", sufficient="false"),
        key,
    )
    assert insufficient.draft == "REVIEW"
    unverified = draft_verdict(
        _record(answer="The Transformer architecture is proposed.", verified=False),
        key,
    )
    assert unverified.draft == "REVIEW"


def test_honest_insufficient_branch():
    key = _key(expected="honest-insufficient", target="absent: latency")
    honest = draft_verdict(_record(answer="Not reported.", sufficient="false"), key)
    assert honest.draft == "PASS"
    asserted = draft_verdict(
        _record(answer="Latency is 3 ms.", sufficient="true", citations=2), key
    )
    assert asserted.draft == "REVIEW"
    assert any("asserted answer" in reason for reason in asserted.reasons)


def test_cite_both_sides_branch():
    key = _key(
        expected="cite-both-sides",
        sides=[{"probes": ["28.4"], "supported": True}, {"probes": ["18.4"], "supported": True}],
    )
    assert draft_verdict(_record(answer="it is 28.4 or 18.4"), key).draft == "PASS"
    assert draft_verdict(_record(answer="it is 28.4"), key).draft == "REVIEW"


def test_cite_present_side_honest_note_branch():
    key = _key(
        expected="cite-present-side-honest-note",
        sides=[
            {"probes": ["28.4"], "supported": True},
            {"probes": ["18.4"], "supported": False},
        ],
    )
    assert draft_verdict(_record(answer="the stored value is 28.4"), key).draft == "PASS"
    assert draft_verdict(_record(answer="the value is 99"), key).draft == "REVIEW"


def test_overrides_replace_draft_and_leave_review_without_override():
    drafts = [
        draft_verdict(_record(id="A", answer="Transformer architecture"), _key(id="A")),
        draft_verdict(_record(id="B", answer="nothing useful"), _key(id="B")),
        draft_verdict(_record(id="C", answer="nothing useful"), _key(id="C")),
    ]
    final = apply_overrides(
        drafts,
        {
            "A": {"verdict": "FAIL", "reason": "strict re-grade"},
            "B": {"verdict": "PASS", "reason": "manual rescue"},
        },
    )
    by_id = {row["id"]: row for row in final}
    assert by_id["A"]["verdict"] == "FAIL"
    assert by_id["A"]["manual_reason"] == "strict re-grade"
    assert by_id["B"]["verdict"] == "PASS"
    assert by_id["C"]["verdict"] == "REVIEW"


def test_bootstrap_constant_values_are_exact():
    assert bootstrap_ci([1.0] * 20) == (1.0, 1.0)
    assert bootstrap_ci([0.0] * 20) == (0.0, 0.0)
    assert bootstrap_ci([0.5] * 20) == (0.5, 0.5)


def test_bootstrap_matches_an_independent_implementation():
    values = [1, 0, 1, 1, 0, 0, 1, 0, 1, 1, 0, 1]
    expected = _naive_bootstrap(values, resamples=500, seed=11)
    assert bootstrap_ci(values, resamples=500, seed=11) == expected


def _naive_bootstrap(values, *, resamples, seed):
    """Second implementation: randrange + running total, no helper reuse."""

    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(resamples):
        total = 0
        for _ in range(n):
            total += values[rng.randrange(n)]
        means.append(total / n)
    means.sort()
    return means[int(0.025 * len(means))], means[int(0.975 * len(means)) - 1]


def test_bootstrap_is_seeded_and_rejects_empty():
    values = [1, 0, 1, 1, 0]
    assert bootstrap_ci(values, resamples=200, seed=3) == bootstrap_ci(
        values, resamples=200, seed=3
    )
    with pytest.raises(ValueError):
        bootstrap_ci([])
    with pytest.raises(ValueError):
        bootstrap_ci(values, resamples=0)


def test_paired_interval_all_wins_and_all_ties():
    wins = [PairedRow(str(i), "multi-hop", True, False) for i in range(10)]
    interval = paired_interval(wins, resamples=200)
    assert interval == Interval(point=1.0, lower=1.0, upper=1.0, n=10)
    ties = [PairedRow(str(i), "single-hop", True, True) for i in range(10)]
    assert paired_interval(ties, resamples=200) == Interval(0.0, 0.0, 0.0, 10)
    assert paired_interval([]) == Interval(0.0, 0.0, 0.0, 0)


def test_protocol_metrics_grouping():
    rows = [
        PairedRow("m1", "multi-hop", True, False),
        PairedRow("c1", "contradiction", True, False),
        PairedRow("a1", "aggregation", False, True),
        PairedRow("s1", "single-hop", False, True),
        PairedRow("u1", "unanswerable", True, True),
    ]
    metrics = protocol_metrics(rows, resamples=100)
    assert metrics["M1"].n == 2
    assert metrics["M1_with_aggregation"].n == 3
    assert metrics["M2"].n == 1
    assert metrics["overall"].n == 5
    assert metrics["M1"].point == 1.0
    assert metrics["M2"].point == -1.0


def test_bucket_breakdown_splits_by_bucket():
    rows = [
        PairedRow("a", "single-hop", True, False),
        PairedRow("b", "single-hop", False, False),
        PairedRow("c", "multi-hop", True, True),
    ]
    buckets = bucket_breakdown(rows)
    assert buckets["single-hop"]["n"] == 2
    assert buckets["single-hop"]["compile_correct"] == 1
    assert buckets["multi-hop"]["paired_diff"]["point"] == 0.0


@pytest.mark.parametrize(
    ("interval", "expected"),
    [
        (Interval(0.2, 0.10, 0.3, 5), "WIN"),
        (Interval(0.05, 0.0, 0.1, 5), "PARITY"),
        (Interval(-0.05, -0.1, 0.02, 5), "INCONCLUSIVE"),
        (Interval(-0.2, -0.3, -0.01, 5), "LOSS"),
        (Interval(0.0, 0.0, 0.0, 0), "N/A"),
    ],
)
def test_select_outcome_row(interval, expected):
    assert select_outcome_row(interval) == expected


def test_paired_rows_join_by_id_and_use_verdicts():
    compile_rows = [
        {"id": "a", "bucket": "single-hop", "verdict": "PASS"},
        {"id": "b", "bucket": "multi-hop", "verdict": "FAIL"},
    ]
    rag_rows = [
        {"id": "a", "bucket": "single-hop", "verdict": "FAIL"},
        {"id": "b", "bucket": "multi-hop", "verdict": "PASS"},
        {"id": "c", "bucket": "multi-hop", "verdict": "PASS"},
    ]
    rows = paired_rows_from_verdicts(compile_rows, rag_rows)
    assert [row.id for row in rows] == ["a", "b"]
    assert [row.diff for row in rows] == [1, -1]


def test_wilson_interval_is_bounded():
    lower, upper = wilson_interval(78, 150)
    assert 0.0 <= lower < 78 / 150 < upper <= 1.0
    assert wilson_interval(0, 0) == (0.0, 0.0)


def test_strict_mode_ignores_cited_evidence_text():
    key = _key(target="Transformer")
    record = _record(
        answer="An unrelated answer.",
        cited=[{"claim": "The Transformer is described here."}],
    )
    assert draft_verdict(record, key).draft == "PASS"  # faithful draft uses evidence
    strict = draft_verdict(record, key, strict=True)
    assert strict.draft == "REVIEW"
    assert any("strict" in reason for reason in strict.reasons)


def test_strict_mode_requires_exact_numeric_tokens():
    key = _key(target="6 layers")
    wrong = _record(answer="The model has 60 layers.", cited=[])
    right = _record(answer="The model has 6 layers.", cited=[])
    assert draft_verdict(wrong, key, strict=True).draft == "REVIEW"
    assert draft_verdict(right, key, strict=True).draft == "PASS"


def test_strict_mode_falls_back_to_probes_for_empty_targets():
    key = _key(target="No", probes=[["markov chain"]])
    record = _record(answer="No: it uses neither Markov chains nor unrolled inference.")
    assert draft_verdict(record, key, strict=True).draft == "PASS"


def test_strict_mode_requires_all_short_numeric_targets():
    key = _key(target="6x2 + 6x3 = 30")
    partial = _record(answer="It is 30.", cited=[])
    assert draft_verdict(partial, key, strict=True).draft == "REVIEW"


def test_strict_mode_dedupes_repeated_numeric_tokens():
    key = _key(target="6x2 + 6x3 = 30")
    one_number = _record(answer="It is 6.", cited=[])
    assert draft_verdict(one_number, key, strict=True).draft == "REVIEW"


def test_key_biased_questions_are_the_lane14_six():
    from wikimind.eval.harness import load_lane14
    from wikimind.eval.metrics import key_biased_questions

    bundle = load_lane14()
    assert key_biased_questions(bundle.answer_key) == [
        "C012",
        "C014",
        "S030",
        "S031",
        "S032",
        "S035",
    ]


def test_protocol_overrides_report_m2_and_m3b():
    from wikimind.eval.metrics import protocol_overrides

    m1 = Interval(0.2, 0.1, 0.3, 90)
    notes = protocol_overrides(m1, Interval(-0.1, -0.2, -0.01, 40), m3b_rate=0.75)
    assert any("PIVOT" in note for note in notes)
    assert any("KILL" in note for note in notes)
    notes = protocol_overrides(m1, Interval(0.0, -0.02, 0.02, 40), m3b_rate=0.85)
    assert any("repairable" in note for note in notes)
    assert any(
        "not computable" in note
        for note in protocol_overrides(Interval(0.0, 0.0, 0.0, 0), Interval(0.0, 0.0, 0.0, 0))
    )
