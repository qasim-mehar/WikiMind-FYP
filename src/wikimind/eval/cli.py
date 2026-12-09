"""``wikimind eval`` -- paired compile-vs-RAG evaluation commands.

Live answering calls real models and therefore requires ``WIKIMIND_LIVE=1``
plus provider keys and a compiled Postgres project. ``--grade-only`` and
``--dry-run`` never touch the network.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from . import harness

app = typer.Typer(
    name="eval",
    help=(
        "Paired compile-vs-RAG evaluation. Live answering requires WIKIMIND_LIVE=1; "
        "--grade-only and --dry-run never call a model."
    ),
    no_args_is_help=True,
)


@app.command()
def run(
    grade_only: Annotated[
        bool,
        typer.Option("--grade-only", help="Re-grade stored Lane 14 answers; no LLM calls."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Exercise the whole pipeline with fake clients."),
    ] = False,
    arm: Annotated[
        str | None,
        typer.Option("--arm", help="Live arm to run: compile, rag, or both."),
    ] = None,
    evidence_dir: Annotated[Path, typer.Option("--evidence-dir")] = harness.DEFAULT_LANE14_DIR,
    out_dir: Annotated[Path, typer.Option("--out-dir")] = harness.DEFAULT_OUT_DIR,
    budget_usd: Annotated[
        float, typer.Option("--budget-usd", help="Hard shadow-cost cap, checked between calls.")
    ] = 5.0,
    seed: Annotated[int, typer.Option("--seed")] = 7,
    resamples: Annotated[int, typer.Option("--resamples")] = 10_000,
    context_chars: Annotated[int, typer.Option("--context-chars")] = 25_000,
    k_each: Annotated[int, typer.Option("--k-each")] = 20,
    final_k: Annotated[int, typer.Option("--final-k")] = 20,
    fusion_k: Annotated[int, typer.Option("--fusion-k")] = 60,
    ann_k: Annotated[int, typer.Option("--ann-k")] = 20,
    hops: Annotated[int, typer.Option("--hops")] = 1,
    claim_cap: Annotated[int, typer.Option("--claim-cap")] = 150,
    rerank: Annotated[str, typer.Option("--rerank", help="mmr, llm, or none.")] = "mmr",
    dsn: Annotated[str | None, typer.Option("--dsn")] = None,
    project: Annotated[str, typer.Option("--project")] = "v0-fixtures",
    costs_path: Annotated[str | None, typer.Option("--costs-path")] = None,
    m3b: Annotated[
        bool, typer.Option("--m3b", help="Also run the blind entailment sample (live only).")
    ] = False,
    m3b_sample: Annotated[
        int,
        typer.Option(
            "--m3b-sample",
            help="Records sampled per arm; each contributes up to 2 judged citations.",
        ),
    ] = 30,
    rag_tuning_hours: Annotated[float, typer.Option("--rag-tuning-hours")] = 0.0,
    compile_tuning_hours: Annotated[float, typer.Option("--compile-tuning-hours")] = 0.0,
    embedding_cache: Annotated[str | None, typer.Option("--embedding-cache")] = None,
    run_id: Annotated[str | None, typer.Option("--run-id")] = None,
) -> None:
    """Run one mode: --grade-only, --dry-run, or a live --arm."""

    selected = sum([grade_only, dry_run, arm is not None])
    if selected != 1:
        typer.echo(
            "error: choose exactly one mode: --grade-only, --dry-run, or --arm {compile,rag,both}",
            err=True,
        )
        raise typer.Exit(2)
    for name, value in (
        ("--resamples", resamples),
        ("--k-each", k_each),
        ("--final-k", final_k),
        ("--ann-k", ann_k),
        ("--hops", hops),
        ("--claim-cap", claim_cap),
        ("--m3b-sample", m3b_sample),
    ):
        if value < 1:
            typer.echo(f"error: {name} must be positive", err=True)
            raise typer.Exit(2)
    for name, value in (
        ("--budget-usd", budget_usd),
        ("--context-chars", context_chars),
        ("--fusion-k", fusion_k),
        ("--rag-tuning-hours", rag_tuning_hours),
        ("--compile-tuning-hours", compile_tuning_hours),
    ):
        if value < 0:
            typer.echo(f"error: {name} must be non-negative", err=True)
            raise typer.Exit(2)

    try:
        if grade_only:
            out, summary = harness.run_grade_only(
                evidence_dir=evidence_dir,
                out_root=out_dir,
                run_id=run_id,
                resamples=resamples,
                seed=seed,
            )
            grade = summary["grade"]
            typer.echo(
                f"grade-only: {grade['passed']}/{grade['total']} PASS "
                f"(draft {grade['draft_counts']}, final {grade['final_counts']})"
            )
            typer.echo(f"reproduced stored verdicts: {summary['reproduced']}")
            typer.echo(f"evidence: {out}")
            if not summary["reproduced"]:
                raise typer.Exit(1)
        elif dry_run:
            out, summary = harness.run_dry_run(
                out_root=out_dir, run_id=run_id, seed=seed, resamples=resamples
            )
            typer.echo(f"dry-run complete: {out}")
            typer.echo(
                "accuracy: "
                + ", ".join(
                    f"{arm}={stats['passed']}/{stats['n']}"
                    for arm, stats in summary["accuracy"].items()
                )
            )
            typer.echo(
                "paired M1/M2: "
                f"{(summary['paired'] or {}).get('M1')} / {(summary['paired'] or {}).get('M2')}"
            )
        else:
            questions = harness.load_questions(evidence_dir / "questions.json")
            answer_key = harness.load_answer_key(
                evidence_dir / "answer_key.json", expected_sha256=harness.ANSWER_KEY_SHA256
            )
            options = harness.LiveOptions(
                arm=arm or "both",
                dsn=dsn,
                project=project,
                costs_path=costs_path,
                budget_usd=budget_usd,
                seed=seed,
                resamples=resamples,
                context_chars=context_chars,
                final_k=final_k,
                k_each=k_each,
                fusion_k=fusion_k,
                ann_k=ann_k,
                hops=hops,
                claim_cap=claim_cap,
                rerank=rerank,
                m3b=m3b,
                m3b_sample=m3b_sample,
                tuning_hours={"rag": rag_tuning_hours, "compile": compile_tuning_hours},
                run_id=run_id,
                out_root=out_dir,
                embedding_cache=embedding_cache,
                questions_path=evidence_dir / "questions.json",
                answer_key_path=evidence_dir / "answer_key.json",
            )
            out, summary = harness.run_live(questions, answer_key, options)
            typer.echo(f"live run complete: {out}")
            typer.echo(f"accuracy: {summary['accuracy']}")
            if summary.get("paired"):
                typer.echo(
                    f"paired M1={summary['paired']['M1']} M2={summary['paired']['M2']} "
                    f"row={summary['paired']['outcome_row']}"
                )
            typer.echo(f"cost: {summary['cost']}")
    except harness.EvalError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc


@app.command()
def grade(
    evidence_dir: Annotated[Path, typer.Option("--evidence-dir")] = harness.DEFAULT_LANE14_DIR,
    out_dir: Annotated[Path, typer.Option("--out-dir")] = harness.DEFAULT_OUT_DIR,
    seed: Annotated[int, typer.Option("--seed")] = 7,
    resamples: Annotated[int, typer.Option("--resamples")] = 10_000,
    run_id: Annotated[str | None, typer.Option("--run-id")] = None,
) -> None:
    """Re-grade the stored Lane 14 answers offline (alias of run --grade-only)."""

    if resamples < 1:
        typer.echo("error: --resamples must be positive", err=True)
        raise typer.Exit(2)
    try:
        out, summary = harness.run_grade_only(
            evidence_dir=evidence_dir,
            out_root=out_dir,
            run_id=run_id,
            resamples=resamples,
            seed=seed,
        )
    except (harness.EvalError, OSError, ValueError, json.JSONDecodeError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    grade_report = summary["grade"]
    typer.echo(
        f"{grade_report['passed']}/{grade_report['total']} PASS "
        f"(expected {grade_report['expected_counts']}); reproduced={summary['reproduced']}"
    )
    typer.echo(f"evidence: {out}")
    if not summary["reproduced"]:
        raise typer.Exit(1)


@app.command()
def report(
    evidence_dir: Annotated[Path, typer.Option("--evidence-dir")] = harness.DEFAULT_OUT_DIR,
    manifest: Annotated[
        bool,
        typer.Option(
            "--manifest",
            help="Regenerate SHA256SUMS.txt (requires every path to be staged/git-tracked).",
        ),
    ] = False,
    allow_untracked: Annotated[
        bool,
        typer.Option("--allow-untracked", hidden=True),
    ] = False,
) -> None:
    """Regenerate REPORT.md (and optionally the evidence manifest) from summary.json."""

    summary_path = evidence_dir / "summary.json"
    if not summary_path.exists():
        typer.echo(f"error: no summary.json in {evidence_dir}", err=True)
        raise typer.Exit(2)
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if manifest and not allow_untracked:
        # The final evidence manifest is strict; record that in the summary
        # before hashing it, so the artifact and the manifest agree.
        summary["manifest_mode"] = "strict"
        harness.write_json(summary_path, summary)
    (evidence_dir / "REPORT.md").write_text(
        harness.render_report(summary), encoding="utf-8", newline="\n"
    )
    typer.echo(f"report: {evidence_dir / 'REPORT.md'}")
    if manifest:
        try:
            path, digest = harness.write_manifest(evidence_dir, require_tracked=not allow_untracked)
        except harness.EvalError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(2) from exc
        typer.echo(f"manifest: {path}")
        typer.echo(f"manifest sha256: {digest}")
