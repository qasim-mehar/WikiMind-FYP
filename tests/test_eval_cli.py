"""CLI-level integration tests through the real root Typer entry point (Ruling 23)."""

from __future__ import annotations

from typer.testing import CliRunner

from wikimind.cli import app

runner = CliRunner()


def test_eval_grade_only_through_the_root_cli(tmp_path):
    result = runner.invoke(
        app,
        ["eval", "run", "--grade-only", "--out-dir", str(tmp_path), "--run-id", "cli-grade"],
    )
    assert result.exit_code == 0, result.output
    assert "78/150 PASS" in result.output
    assert "reproduced stored verdicts: True" in result.output
    assert (tmp_path / "cli-grade" / "summary.json").exists()


def test_eval_dry_run_through_the_root_cli(tmp_path):
    result = runner.invoke(
        app,
        ["eval", "run", "--dry-run", "--out-dir", str(tmp_path), "--run-id", "cli-dry"],
    )
    assert result.exit_code == 0, result.output
    assert "dry-run complete" in result.output
    assert (tmp_path / "cli-dry" / "SHA256SUMS.txt").exists()


def test_eval_live_requires_wikimind_live(tmp_path, monkeypatch):
    monkeypatch.delenv("WIKIMIND_LIVE", raising=False)
    result = runner.invoke(app, ["eval", "run", "--arm", "rag", "--out-dir", str(tmp_path)])
    assert result.exit_code == 2
    assert "WIKIMIND_LIVE" in result.output


def test_eval_requires_exactly_one_mode():
    result = runner.invoke(app, ["eval", "run"])
    assert result.exit_code == 2
    assert "exactly one mode" in result.output


def test_eval_help_lists_the_commands():
    result = runner.invoke(app, ["eval", "--help"])
    assert result.exit_code == 0, result.output
    for command in ("run", "grade", "report"):
        assert command in result.output


def test_eval_grade_command_writes_evidence(tmp_path):
    result = runner.invoke(
        app, ["eval", "grade", "--out-dir", str(tmp_path), "--run-id", "cli-grade-2"]
    )
    assert result.exit_code == 0, result.output
    assert "reproduced=True" in result.output


def test_eval_report_regenerates_the_report(tmp_path):
    runner.invoke(
        app,
        ["eval", "run", "--grade-only", "--out-dir", str(tmp_path), "--run-id", "cli-report"],
    )
    result = runner.invoke(app, ["eval", "report", "--evidence-dir", str(tmp_path / "cli-report")])
    assert result.exit_code == 0, result.output
    assert "report:" in result.output


def test_eval_report_manifest_refuses_untracked_evidence(tmp_path):
    runner.invoke(
        app,
        ["eval", "run", "--grade-only", "--out-dir", str(tmp_path), "--run-id", "cli-manifest"],
    )
    result = runner.invoke(
        app,
        [
            "eval",
            "report",
            "--evidence-dir",
            str(tmp_path / "cli-manifest"),
            "--manifest",
        ],
    )
    assert result.exit_code == 2
    assert "git-tracked" in result.output or "outside the repository" in result.output
