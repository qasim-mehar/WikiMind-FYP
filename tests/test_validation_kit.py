"""Tests for the human-validation kit in ``tools/validation/``.

``tools/`` is not on the pytest path, so this file inserts the repository
root before importing the helper package. The helpers are stdlib-only and
never import the product engine.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.validation import analyze_audit, power_check, sample_audit

BUCKETS = ["single-hop", "multi-hop", "contradiction", "aggregation", "unanswerable"]


def _records(n: int = 40) -> list[sample_audit.AnswerRecord]:
    return [
        sample_audit.AnswerRecord(
            id=f"Q{i:03d}",
            bucket=BUCKETS[i % len(BUCKETS)],
            question=f"Question number {i}?",
            answer=f"Plain answer number {i}.",
            cited_evidence=f"[c-{i:012x}] source-{i} — supporting text",
            arm="baseline" if i % 2 else "compile",
            meta={
                "agent_verdict": "PASS" if i % 3 else "FAIL",
                "draft_verdict": "REVIEW",
                "override": {"verdict": "FAIL", "reason": "sealed reason"},
            },
        )
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# Sampling and blinding
# ---------------------------------------------------------------------------
def test_allocation_is_proportional_for_lane14_mix():
    sizes = {
        "single-hop": 40,
        "multi-hop": 60,
        "contradiction": 22,
        "aggregation": 8,
        "unanswerable": 20,
    }
    assert sample_audit.allocate(sizes, 30) == {
        "single-hop": 8,
        "multi-hop": 12,
        "contradiction": 4,
        "aggregation": 2,
        "unanswerable": 4,
    }


def test_allocation_small_n_takes_whole_buckets():
    sizes = {"a": 1, "b": 9, "c": 5}
    assert sample_audit.allocate(sizes, 2) == {"a": 0, "b": 1, "c": 1}
    # n >= number of buckets: proportional, tiny bucket may get 0
    assert sum(sample_audit.allocate(sizes, 4).values()) == 4


def test_allocation_edges():
    sizes = {"a": 2, "b": 3}
    assert sample_audit.allocate(sizes, 10) == sizes  # n larger than the pool
    assert sample_audit.allocate({"a": 0, "b": 5}, 2) == {"a": 0, "b": 2}


def test_sampling_is_seeded_and_shuffled():
    records = _records()
    first = sample_audit.sample(records, 10, seed=7)
    second = sample_audit.sample(records, 10, seed=7)
    other = sample_audit.sample(records, 10, seed=8)
    assert [r.id for r in first] == [r.id for r in second]
    assert [r.id for r in first] != [r.id for r in other]
    assert len({r.bucket for r in first}) == 5


def test_outputs_are_byte_identical_with_same_seed(tmp_path):
    records = _records()
    chosen = sample_audit.sample(records, 12, seed=99)
    one = sample_audit.write_outputs(chosen, tmp_path / "one", seed=99, n_requested=12)
    two = sample_audit.write_outputs(chosen, tmp_path / "two", seed=99, n_requested=12)
    for name in one:
        assert one[name].read_bytes() == two[name].read_bytes(), name


def test_sheet_contains_no_arm_or_verdict_fields(tmp_path):
    chosen = sample_audit.sample(_records(), 12, seed=3)
    paths = sample_audit.write_outputs(chosen, tmp_path, seed=3, n_requested=12)
    with paths["sheet_csv"].open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        assert tuple(reader.fieldnames or ()) == sample_audit.SHEET_COLUMNS
        values = [value for row in reader for value in row.values()]
    banned = ("baseline", "compile", "PASS", "FAIL", "override", "agent", "REVIEW")
    for value in values:
        for token in banned:
            assert token not in value, (token, value)
    key = json.loads(paths["key"].read_text(encoding="utf-8"))
    assert {"agent_verdict", "override", "arm", "bucket"} <= set(key["rows"][0])
    markdown = paths["sheet_md"].read_text(encoding="utf-8")
    for token in ("agent_verdict", "override", "baseline", "compile", "REVIEW", "draft"):
        assert token not in markdown


def test_answer_key_can_supply_a_missing_question(tmp_path):
    answers = tmp_path / "answers.jsonl"
    answers.write_text(
        json.dumps({"id": "Q9", "bucket": "b", "answer": "a"}) + "\n", encoding="utf-8"
    )
    records = sample_audit.load_answers_jsonl(answers)
    merged = sample_audit.merge_answer_key(
        records, {"Q9": {"question": "What is Q9?", "expected": "answer-present"}}
    )
    sample_audit.validate_records(merged)
    assert merged[0].question == "What is Q9?"
    assert merged[0].meta["expected"] == "answer-present"


def test_leak_scan_flags_ids_and_buckets():
    records = [
        sample_audit.AnswerRecord(
            id="M007",
            bucket="multi-hop",
            question="What did M007 claim?",
            answer="A multi-hop answer.",
        )
    ]
    findings = sample_audit.leak_scan(records)
    assert "question:id" in findings
    assert "answer:bucket" in findings


def test_key_can_be_written_outside_the_sheet_directory(tmp_path):
    chosen = sample_audit.sample(_records(), 6, seed=4)
    paths = sample_audit.write_outputs(
        chosen,
        tmp_path / "sheet",
        seed=4,
        n_requested=6,
        key_path=tmp_path / "sealed" / "key.json",
    )
    assert not (tmp_path / "sheet" / "key.json").exists()
    assert paths["key"] == tmp_path / "sealed" / "key.json"
    assert paths["key"].exists()


def test_key_reserved_fields_win_over_input_metadata():
    record = sample_audit.AnswerRecord(
        id="Q1",
        bucket="b",
        question="q",
        answer="a",
        meta={"row": "Z99", "id": "EVIL", "agent_verdict": "PASS"},
    )
    entry = record.key_entry("A01")
    assert entry["row"] == "A01"
    assert entry["id"] == "Q1"
    assert entry["agent_verdict"] == "PASS"


def test_key_out_cannot_overwrite_the_sheet(tmp_path):
    chosen = sample_audit.sample(_records(), 3, seed=2)
    with pytest.raises(ValueError, match="collides"):
        sample_audit.write_outputs(
            chosen,
            tmp_path,
            seed=2,
            n_requested=3,
            key_path=tmp_path / "audit_sheet.csv",
        )


def _answers_file(tmp_path: Path) -> Path:
    path = tmp_path / "answers.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(
                {
                    "id": f"Q{i}",
                    "bucket": BUCKETS[i % len(BUCKETS)],
                    "question": f"Question {i}?",
                    "answer": f"Answer {i}.",
                    "arm": "baseline" if i % 2 else "compile",
                }
            )
            for i in range(6)
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def test_main_is_deterministic_with_the_same_seed(tmp_path):
    answers = _answers_file(tmp_path)
    for out in ("one", "two"):
        assert (
            sample_audit.main(
                [
                    "--answers",
                    str(answers),
                    "--n",
                    "4",
                    "--seed",
                    "11",
                    "--out",
                    str(tmp_path / out),
                ]
            )
            == 0
        )
    for name in ("audit_sheet.md", "audit_sheet.csv"):
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()


def test_strict_mode_exits_two_on_a_leak(tmp_path):
    answers = tmp_path / "answers.jsonl"
    answers.write_text(
        json.dumps(
            {
                "id": "Q1",
                "bucket": "b",
                "question": "q?",
                "answer": "This came from the baseline arm.",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    common = ["--answers", str(answers), "--n", "1", "--seed", "1"]
    assert sample_audit.main([*common, "--out", str(tmp_path / "warn")]) == 0
    assert sample_audit.main([*common, "--out", str(tmp_path / "strict"), "--strict"]) == 2


def test_leak_scan_flags_arm_and_verdict_tokens():
    records = [
        sample_audit.AnswerRecord(
            id="X1",
            bucket="b",
            question="q",
            answer="This came from the baseline arm with a PASS verdict; retrieval: 20 seeds",
        )
    ]
    findings = sample_audit.leak_scan(records)
    assert "answer:arm" in findings
    assert "answer:verdict" in findings
    assert "answer:run_internals" in findings


def test_lane14_adapter_parses_final_answers_only():
    lane14 = ROOT / "lane14-evidence"
    if not lane14.exists():
        pytest.skip("lane14-evidence not present")
    records = sample_audit.load_lane14(lane14)
    assert len(records) == 150
    for record in records:
        assert record.answer
        assert "retrieval:" not in record.answer
        assert "shadow:" not in record.answer
        assert "wall:" not in record.answer
        assert "window1" not in (record.meta or {}).get("source_file", "")
        assert (record.meta or {}).get("agent_verdict") in {"PASS", "FAIL"}


def test_lane14_sampler_is_blind_and_deterministic():
    lane14 = ROOT / "lane14-evidence"
    if not lane14.exists():
        pytest.skip("lane14-evidence not present")
    records = sample_audit.load_lane14(lane14)
    first = sample_audit.sample(records, 30, seed=20261208)
    second = sample_audit.sample(records, 30, seed=20261208)
    assert [r.id for r in first] == [r.id for r in second]
    assert len(first) == 30
    assert sample_audit.leak_scan(first) == {}
    for record in first:
        assert record.id not in record.question
        assert record.answer and record.question


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
def _ratings() -> tuple[list[str], list[str]]:
    human = ["PASS"] * 25 + ["FAIL"] * 25
    agent = ["PASS"] * 20 + ["FAIL"] * 5 + ["PASS"] * 10 + ["FAIL"] * 15
    return human, agent


def test_kappa_known_value():
    human, agent = _ratings()
    assert analyze_audit.cohen_kappa(human, agent) == pytest.approx(0.4)


def test_kappa_perfect_and_undefined():
    assert analyze_audit.cohen_kappa(["PASS", "FAIL"], ["PASS", "FAIL"]) == 1.0
    assert analyze_audit.cohen_kappa(["PASS"], ["PASS"]) is None


def _write_key(tmp_path: Path) -> Path:
    key = {
        "seed": 1,
        "rows": [
            {
                "row": "A01",
                "id": "Q1",
                "bucket": "single-hop",
                "arm": "compile",
                "agent_verdict": "PASS",
            },
            {
                "row": "A02",
                "id": "Q2",
                "bucket": "single-hop",
                "arm": "compile",
                "agent_verdict": "FAIL",
            },
            {
                "row": "A03",
                "id": "Q3",
                "bucket": "multi-hop",
                "arm": "compile",
                "agent_verdict": "PASS",
            },
            {
                "row": "A04",
                "id": "Q4",
                "bucket": "multi-hop",
                "arm": "compile",
                "agent_verdict": "FAIL",
            },
        ],
    }
    path = tmp_path / "key.json"
    path.write_text(json.dumps(key), encoding="utf-8")
    return path


def _write_sheet(tmp_path: Path) -> Path:
    path = tmp_path / "sheet.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["row", "human_verdict", "human_notes"])
        writer.writeheader()
        writer.writerow({"row": "A01", "human_verdict": "PASS", "human_notes": "ok"})
        writer.writerow({"row": "A02", "human_verdict": "FAIL", "human_notes": "ok"})
        writer.writerow({"row": "A03", "human_verdict": "FAIL", "human_notes": "missed a claim"})
        writer.writerow(
            {"row": "A04", "human_verdict": "INSUFFICIENT", "human_notes": "empty answer"}
        )
    return path


def test_analysis_end_to_end(tmp_path):
    key = analyze_audit.load_key(_write_key(tmp_path))
    sheet = analyze_audit.load_sheet(_write_sheet(tmp_path))
    summary = analyze_audit.summarize(analyze_audit.join_rows(key, sheet))
    assert summary["n_rows"] == 4
    assert summary["n_graded_pass_fail"] == 3
    assert summary["n_agree"] == 2
    assert summary["raw_agreement"] == pytest.approx(2 / 3)
    assert summary["kappa_binary"] == pytest.approx(0.4)
    assert summary["n_insufficient"] == 1
    assert summary["n_three_class"] == 4  # INSUFFICIENT rows enter the 3-class view
    assert summary["per_bucket"]["single-hop"]["agree"] == 2
    assert summary["per_bucket"]["multi-hop"]["kappa"] is None
    dispute_rows = {d["row"] for d in summary["disputes"]}
    assert dispute_rows == {"A03", "A04"}
    markdown = analyze_audit.render_markdown(summary)
    assert "Cohen's kappa" in markdown


def test_analysis_accepts_excel_utf8_bom_sheet(tmp_path):
    path = tmp_path / "sheet.csv"
    path.write_bytes(b"\xef\xbb\xbfrow,human_verdict,human_notes\nA01,PASS,ok\n")
    assert analyze_audit.load_sheet(path)["A01"] == ("PASS", "ok")


def test_analysis_rejects_duplicate_rows(tmp_path):
    path = tmp_path / "sheet.csv"
    path.write_text(
        "row,human_verdict,human_notes\nA01,PASS,first\nA01,FAIL,second\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate row"):
        analyze_audit.load_sheet(path)


def test_analysis_rejects_unknown_verdict_with_row_label(tmp_path):
    path = tmp_path / "sheet.csv"
    path.write_text("row,human_verdict,human_notes\nA01,MAYBE,?\n", encoding="utf-8")
    with pytest.raises(ValueError, match="row A01"):
        analyze_audit.load_sheet(path)


def test_analysis_rejects_unknown_sheet_rows(tmp_path):
    key = analyze_audit.load_key(_write_key(tmp_path))
    sheet = analyze_audit.load_sheet(_write_sheet(tmp_path))
    sheet["ZZZ"] = ("PASS", "")
    with pytest.raises(ValueError, match="not present in key"):
        analyze_audit.join_rows(key, sheet)


# ---------------------------------------------------------------------------
# Power check
# ---------------------------------------------------------------------------
def test_student_t_quantile_known_values():
    assert power_check.t_ppf(0.975, 19) == pytest.approx(2.093, abs=0.001)
    assert power_check.t_ppf(0.975, 9) == pytest.approx(2.262, abs=0.001)
    assert power_check.t_ppf(0.975, 1000) == pytest.approx(1.962, abs=0.001)


@pytest.mark.parametrize(
    ("sd", "target"),
    [(0.1, 0.10), (0.05, 0.08), (0.22, 0.10), (0.22, 0.08), (0.35, 0.08)],
)
def test_required_n_is_minimal(sd, target):
    n = power_check.required_n(sd, target)
    assert power_check.ci_half_width(sd, n) <= target
    if n > 2:
        assert power_check.ci_half_width(sd, n - 1) > target


def test_required_n_hits_target_half_width():
    sd = 0.22
    n = power_check.required_n(sd, 0.10)
    assert n == 22
    assert power_check.ci_half_width(sd, n) <= 0.10
    assert power_check.ci_half_width(sd, n - 1) > 0.10


def test_required_n_zero_sd_is_two():
    assert power_check.required_n(0.0, 0.10) == 2


def test_power_rejects_nan_and_out_of_range(tmp_path):
    path = tmp_path / "pilot.jsonl"
    path.write_text('{"id": "P1", "d": NaN}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="finite"):
        power_check.load_paired(path)
    path.write_text('{"id": "P1", "baseline": 2, "compile": 1}\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        power_check.load_paired(path)


def test_power_summary_with_hand_computed_values():
    ds = [1.0, 0.0, -1.0, 1.0, 0.0]
    records = [power_check.PairedRecord(f"P{i}", 0.0, d) for i, d in enumerate(ds)]
    summary = power_check.summarize(records, targets=(8, 10))
    assert summary.n == 5
    assert summary.mean_d == pytest.approx(0.2)
    assert summary.sd_d == pytest.approx(0.8366600265, abs=1e-9)
    assert summary.half_width == pytest.approx(power_check.t_ppf(0.975, 4) * summary.sd_d / 5**0.5)
    assert 8 in summary.required_n and 10 in summary.required_n
    assert summary.required_n[8] >= summary.required_n[10]
    markdown = power_check.render_markdown(summary, source="pilot.jsonl")
    assert "Required paired questions" in markdown


def test_power_loads_jsonl_and_csv(tmp_path):
    jsonl = tmp_path / "pilot.jsonl"
    jsonl.write_text(
        "\n".join(
            [
                json.dumps({"id": "P1", "baseline": 0, "compile": 1}),
                json.dumps({"id": "P2", "baseline_correct": 1, "compile_correct": 0}),
                json.dumps({"id": "P3", "d": 0}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    csv_path = tmp_path / "pilot.csv"
    csv_path.write_text("id,baseline,compile\nP1,0,1\nP2,1,0\nP3,1,1\n", encoding="utf-8")
    assert [r.d for r in power_check.load_paired(jsonl)] == [1.0, -1.0, 0.0]
    assert [r.d for r in power_check.load_paired(csv_path)] == [1.0, -1.0, 0.0]


def test_bootstrap_is_seeded():
    values = [1.0, 0.0, -1.0, 1.0, 0.0, 1.0]
    assert power_check.bootstrap_ci(values, seed=5) == power_check.bootstrap_ci(values, seed=5)
    assert power_check.bootstrap_ci(values, seed=5, resamples=2000) == power_check.bootstrap_ci(
        values, seed=5, resamples=2000
    )


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
def test_interview_script_has_no_product_pitch_before_disclosure():
    text = (ROOT / "docs" / "validation" / "interview-script.md").read_text(encoding="utf-8")
    marker = "Final section — disclosure"
    assert marker in text
    before, after = text.split(marker, 1)
    assert "Compendium" in after
    for name in ("Compendium", "WikiMind"):
        assert name not in before


def test_rubric_defines_all_three_verdicts():
    text = (ROOT / "docs" / "validation" / "audit-rubric.md").read_text(encoding="utf-8")
    for verdict in ("PASS", "FAIL", "INSUFFICIENT"):
        assert verdict in text
    assert "Ruling 25" in text
