"""Harness plumbing: dry run, resume, budget, manifest, adapters, M3b."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from wikimind.eval.harness import (
    DRY_ANSWER_KEY,
    DRY_QUESTIONS,
    REPO_ROOT,
    AnswerRecord,
    Budget,
    EvalError,
    EvidenceError,
    Question,
    append_jsonl,
    arm_accuracy,
    assert_paths_tracked,
    latest_rows,
    m3b_sample,
    read_jsonl,
    record_from_compile,
    run_arms,
    run_dry_run,
    verdict_rows,
    write_manifest,
)
from wikimind.llm.cost import CostMeter, InMemorySink
from wikimind.llm.fakes import FakeLLM
from wikimind.llm.protocols import Usage
from wikimind.prices import GEMINI_MODEL


def _record(arm: str, question: Question) -> AnswerRecord:
    return AnswerRecord(
        id=question.id,
        bucket=question.bucket,
        arm=arm,
        answer="answer",
        sufficient=True,
        citations=0,
        prose_refs=0,
        verified=True,
        problems=(),
        shadow_usd=0.0,
        wall_s=0.0,
    )


def test_dry_run_writes_the_full_evidence_set(tmp_path):
    out, summary = run_dry_run(out_root=tmp_path, run_id="dry-test")
    for name in (
        "config.json",
        "answers-compile.jsonl",
        "answers-rag.jsonl",
        "verdicts.jsonl",
        "summary.json",
        "REPORT.md",
        "SHA256SUMS.txt",
    ):
        assert (out / name).exists(), name
    stored = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert stored["mode"] == "dry-run"
    assert stored["manifest_mode"] == "dry-run"
    assert stored["paired"]["M1"]["n"] == 1
    assert stored["paired"]["M2"]["n"] == 2
    assert stored["retrieval_self_check"]["computable"]
    assert stored["retrieval_self_check"]["hybrid_recall"] is True
    assert (
        summary["manifest"]["sha256"]
        == hashlib.sha256((out / "SHA256SUMS.txt").read_bytes()).hexdigest()
    )
    listed = (out / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    assert listed and all("  " in line for line in listed)
    for line in listed:
        digest, relative = line.split("  ", 1)
        assert hashlib.sha256((out / relative).read_bytes()).hexdigest() == digest


def test_dry_run_resumes_idempotently(tmp_path):
    out, _ = run_dry_run(out_root=tmp_path, run_id="dry-test")
    first = read_jsonl(out / "answers-rag.jsonl")
    assert len(first) == len(DRY_QUESTIONS)
    run_dry_run(out_root=tmp_path, run_id="dry-test")
    second = read_jsonl(out / "answers-rag.jsonl")
    assert len(second) == len(DRY_QUESTIONS)
    assert [row["id"] for row in second] == [question.id for question in DRY_QUESTIONS]


def test_budget_stops_cleanly(tmp_path):
    meter = CostMeter(InMemorySink())
    questions = [Question(id=f"Q{index}", bucket="single-hop", question="q") for index in range(5)]

    def runner(question: Question) -> AnswerRecord:
        meter.record(call_site="qa.answer", model=GEMINI_MODEL, in_tokens=1000, out_tokens=100)
        return _record("rag", question)

    outcome = run_arms(
        questions,
        {"rag": runner},
        {"rag": tmp_path / "answers.jsonl"},
        meter=meter,
        budget=Budget(cap_usd=0.0001),
        seed=1,
    )
    assert outcome.stopped_by_budget
    assert len(outcome.records["rag"]) == 1
    assert meter.total_shadow_cost_usd > 0.0001


def test_manifest_requires_git_tracked_paths(tmp_path):
    (tmp_path / "evidence.json").write_text("{}", encoding="utf-8")
    with pytest.raises(EvidenceError):
        write_manifest(tmp_path, require_tracked=True, root=REPO_ROOT)
    manifest, digest = write_manifest(tmp_path, require_tracked=False)
    assert manifest.exists()
    assert digest == hashlib.sha256(manifest.read_bytes()).hexdigest()


def test_manifest_rejects_an_untracked_file_inside_a_git_repo(tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    evidence = repo / "eval-evidence"
    evidence.mkdir()
    (evidence / "summary.json").write_text("{}", encoding="utf-8")
    with pytest.raises(EvidenceError):
        write_manifest(evidence, require_tracked=True, root=repo)
    subprocess.run(["git", "add", "eval-evidence/summary.json"], cwd=repo, check=True)
    manifest, _ = write_manifest(evidence, require_tracked=True, root=repo)
    assert manifest.exists()


def test_assert_paths_tracked_accepts_a_tracked_file_and_rejects_outside_paths(tmp_path):
    assert_paths_tracked([REPO_ROOT / "AGENTS.md"], root=REPO_ROOT)
    (tmp_path / "untracked.txt").write_text("x", encoding="utf-8")
    with pytest.raises(EvidenceError):
        assert_paths_tracked([tmp_path / "untracked.txt"], root=REPO_ROOT)


def test_verdict_rows_missing_answer_is_conservative_fail():
    rows = verdict_rows({}, DRY_QUESTIONS, DRY_ANSWER_KEY)
    assert len(rows) == len(DRY_QUESTIONS)
    assert all(row["verdict"] == "FAIL" for row in rows)
    assert all("unanswered = FAIL" in row["reasons"][0] for row in rows)


def test_record_from_compile_flags_unresolved_citation():
    question = Question(id="X", bucket="single-hop", question="q")
    fake_result = SimpleNamespace(
        answer="Grounded [c-deadbeef0000].",
        sufficient=True,
        citations=(
            SimpleNamespace(claim_id="deadbeef-0000-0000-0000-000000000000", document_slug="doc"),
        ),
        claims=(),
        seeds=(),
        truncated=False,
        shadow_cost_usd=0.0,
        wall_time_s=0.0,
    )
    record = record_from_compile(fake_result, question)
    assert not record.verified
    assert any("unresolved citation" in problem for problem in record.problems)


def test_m3b_sample_is_blind_and_metered():
    meter = CostMeter(InMemorySink())
    judge = FakeLLM(
        [{"entailed": True, "reason": "supported"}],
        usage=Usage(in_tokens=10, out_tokens=5),
        meter=meter,
    )
    record = AnswerRecord(
        id="Q1",
        bucket="single-hop",
        arm="rag",
        answer="Yes [doc:a#aaaa1111bbbb2222].",
        sufficient=True,
        citations=1,
        prose_refs=1,
        verified=True,
        problems=(),
        shadow_usd=0.0,
        wall_s=0.0,
        cited=({"ref": "doc:a#aaaa1111bbbb2222", "claim": "chunk text"},),
    )
    payload = m3b_sample([record], judge=judge, meter=meter, sample_n=1, seed=1)
    assert payload["judgments"] == 1
    assert payload["entailment_rate"] == 1.0
    assert payload["blind"] is True
    assert payload["random_order"] is True
    assert "rag" not in judge.calls[0].user.lower()
    assert "[citation]" in judge.calls[0].user
    assert "doc:a#" not in judge.calls[0].user
    assert payload["by_arm"]["rag"]["judgments"] == 1
    assert [event.call_site for event in meter.events] == ["judge.m3b_entailment"]


def test_m3b_sample_is_stratified_per_arm():
    meter = CostMeter(InMemorySink())
    judge = FakeLLM(
        [
            {"entailed": True, "reason": "one"},
            {"entailed": False, "reason": "two"},
        ],
        usage=Usage(in_tokens=10, out_tokens=5),
        meter=meter,
    )

    def _arm_record(arm: str) -> AnswerRecord:
        return AnswerRecord(
            id=f"Q-{arm}",
            bucket="single-hop",
            arm=arm,
            answer="Answer [ref].",
            sufficient=True,
            citations=1,
            prose_refs=1,
            verified=True,
            problems=(),
            shadow_usd=0.0,
            wall_s=0.0,
            cited=({"ref": "ref", "claim": "passage text"},),
        )

    payload = m3b_sample(
        [_arm_record("compile"), _arm_record("rag")], judge=judge, meter=meter, sample_n=2, seed=1
    )
    assert set(payload["by_arm"]) == {"compile", "rag"}
    assert all(stats["judgments"] == 1 for stats in payload["by_arm"].values())


def test_resume_refuses_a_changed_configuration(tmp_path):
    run_dry_run(out_root=tmp_path, run_id="resume-same", seed=7)
    with pytest.raises(EvalError):
        run_dry_run(out_root=tmp_path, run_id="resume-same", seed=8)


def test_compile_runner_reports_per_answer_cost_delta(monkeypatch):
    from wikimind.eval.harness import make_compile_runner
    from wikimind.qa import pipeline

    meter = CostMeter(InMemorySink())

    def fake_answer_question(conn, project_id, question, **kwargs):
        kwargs["meter"].record(
            call_site="qa.answer", model=GEMINI_MODEL, in_tokens=1000, out_tokens=10
        )
        return SimpleNamespace(
            answer="ok",
            sufficient=True,
            citations=(),
            claims=(),
            seeds=(),
            truncated=False,
            shadow_cost_usd=kwargs["meter"].total_shadow_cost_usd,
            wall_time_s=0.0,
            unverified_removed=0,
        )

    monkeypatch.setattr(pipeline, "answer_question", fake_answer_question)
    runner = make_compile_runner(
        conn=None, project_id=None, drafter=None, embedder=None, meter=meter
    )
    first = runner(Question(id="Q1", bucket="single-hop", question="q1"))
    second = runner(Question(id="Q2", bucket="single-hop", question="q2"))
    assert first.shadow_usd > 0
    assert first.shadow_usd == pytest.approx(second.shadow_usd)


def test_load_answer_key_verifies_the_pin(tmp_path):
    from wikimind.eval.harness import ANSWER_KEY_SHA256, DEFAULT_LANE14_DIR, load_answer_key

    key = load_answer_key(DEFAULT_LANE14_DIR / "answer_key.json", expected_sha256=ANSWER_KEY_SHA256)
    assert len(key) == 150
    tampered = tmp_path / "answer_key.json"
    tampered.write_text('{"answer_key": []}', encoding="utf-8")
    with pytest.raises(EvidenceError):
        load_answer_key(tampered, expected_sha256=ANSWER_KEY_SHA256)


def test_paired_summary_records_exclusions():
    from wikimind.eval.harness import paired_summary

    compile_rows = [
        {"id": "a", "bucket": "single-hop", "verdict": "PASS", "draft": "PASS"},
        {"id": "b", "bucket": "single-hop", "verdict": "FAIL", "draft": "MISSING"},
    ]
    rag_rows = [
        {"id": "a", "bucket": "single-hop", "verdict": "FAIL", "draft": "PASS"},
        {"id": "b", "bucket": "single-hop", "verdict": "PASS", "draft": "PASS"},
    ]
    summary = paired_summary(compile_rows, rag_rows, answer_key={})
    assert summary["n_paired"] == 1
    assert summary["excluded_ids"] == ["b"]


def test_error_rows_are_excluded_from_pairing():
    from wikimind.eval.harness import paired_summary

    question = Question(id="Q1", bucket="single-hop", question="q")
    errored = AnswerRecord.missing(question, "rag", "provider exploded")
    rows = verdict_rows(
        {"Q1": errored},
        [question],
        {"Q1": {"id": "Q1", "expected": "answer-present", "target": "x"}},
    )
    assert rows[0]["draft"] == "MISSING"
    summary = paired_summary(
        [{"id": "Q1", "bucket": "single-hop", "verdict": "PASS", "draft": "PASS"}],
        rows,
        answer_key={},
    )
    assert summary["n_paired"] == 0
    assert summary["excluded_ids"] == ["Q1"]


def test_arm_order_is_seeded_and_recorded(tmp_path):
    questions = [Question(id=f"Q{index}", bucket="single-hop", question="q") for index in range(4)]

    def run_once(root: Path):
        meter = CostMeter(InMemorySink())
        return run_arms(
            questions,
            {
                "compile": lambda question: _record("compile", question),
                "rag": lambda question: _record("rag", question),
            },
            {"compile": root / "c.jsonl", "rag": root / "r.jsonl"},
            meter=meter,
            seed=5,
        )

    first = run_once(tmp_path / "one")
    (tmp_path / "one").mkdir(exist_ok=True)
    second = run_once(tmp_path / "one")
    assert first.arm_order == second.arm_order
    assert all(sorted(order) == ["compile", "rag"] for order in first.arm_order.values())
    assert set(first.arm_order) == {question.id for question in questions}


def test_arm_accuracy_counts_pass():
    stats = arm_accuracy(
        [{"verdict": "PASS"}, {"verdict": "FAIL"}, {"verdict": "PASS"}], resamples=100
    )
    assert stats["n"] == 3
    assert stats["passed"] == 2
    assert abs(stats["rate"] - 2 / 3) < 1e-12


def test_append_only_checkpoint_keeps_the_last_row(tmp_path):
    path = tmp_path / "answers.jsonl"
    append_jsonl(path, {"id": "Q1", "value": 1})
    append_jsonl(path, {"id": "Q1", "value": 2})
    assert latest_rows(path)["Q1"]["value"] == 2
    assert len(read_jsonl(path)) == 2
