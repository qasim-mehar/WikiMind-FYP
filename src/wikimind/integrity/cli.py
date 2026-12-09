"""CLI: ``wikimind integrity <command>``.

None of these commands issues an LLM call.  The root app in ``wikimind.cli``
mounts this sub-app; ``python -m wikimind.integrity.cli`` also works.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, NoReturn, cast
from uuid import UUID

import psycopg
import typer
from psycopg.rows import dict_row

from wikimind.config import get_settings, redact
from wikimind.db.connection import connect, database_name

from .answers import AnswerDocument, load_answer_document, verify_answer
from .checks import check_provenance
from .contradictions import list_contradictions
from .costs import import_costs
from .drill import run_drills_in_sandbox
from .freshness import DEFAULT_THRESHOLDS, Volatility, parse_thresholds, sweep, trust_view
from .ledger import verify_ledger
from .model import IntegrityReport
from .removal import MODE_TOMBSTONE, remove_document, restore_document, scan_leaks
from .verification import record_unverification, record_verification, validate_actor

app = typer.Typer(
    name="integrity",
    help="Provenance checks, audit writers and ledger verification (no LLM calls).",
)

DsnOption = Annotated[
    str | None,
    typer.Option("--dsn", help="Postgres DSN; defaults to WIKIMIND_DB."),
]
JsonOption = Annotated[
    bool,
    typer.Option("--json", help="Emit the machine-readable summary as JSON."),
]
ProjectOption = Annotated[
    str | None,
    typer.Option(
        "--project",
        help="Project name or UUID; required when the node slug is not unique.",
    ),
]


def _connect(dsn: str | None) -> psycopg.Connection:
    resolved = dsn or get_settings().db_dsn
    if not resolved:
        typer.echo("error: no database DSN configured; set WIKIMIND_DB or pass --dsn", err=True)
        raise typer.Exit(2)
    try:
        return connect(resolved, row_factory=dict_row, autocommit=True)
    except psycopg.Error as exc:
        _db_error(exc)


def _project_id(conn: psycopg.Connection, ref: str) -> UUID:
    from wikimind.compile.errors import CompileError
    from wikimind.compile.graph import resolve_project

    try:
        return resolve_project(conn, ref).id
    except CompileError as exc:
        typer.echo(f"error: {redact(str(exc))}", err=True)
        raise typer.Exit(2) from exc


def _finish(report: IntegrityReport, as_json: bool, *, show_rows: bool = False) -> None:
    if as_json:
        typer.echo(json.dumps(report.to_dict(), sort_keys=True, default=str))
    else:
        typer.echo(report.render())
        if show_rows:
            for row in report.rows:
                typer.echo(
                    "  contradiction {edge_id}: claim={claim_id} document={document_sha256} "
                    "nodes={src_node}->{dst_node} unit={unit_channel_id}/{unit_compile_version}".format(
                        **row
                    )
                )
    raise typer.Exit(report.exit_code)


def _db_error(exc: psycopg.Error) -> NoReturn:
    typer.echo(f"error: {redact(str(exc))}", err=True)
    raise typer.Exit(2)


def _parse_at(value: str | None) -> datetime:
    """Parse an ISO-8601 instant; naive input is taken as UTC, default now."""

    if value is None:
        return datetime.now(UTC)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"--at is not ISO-8601: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _resolve_node(
    conn: psycopg.Connection, ref: str, project: str | None
) -> tuple[UUID, str, UUID]:
    """Resolve a slug (or node UUID) to ``(node_id, slug, project_id)``.

    With ``--project`` the lookup is project-scoped.  Without it identity must
    be unambiguous: exactly one node may match, otherwise the command refuses
    rather than guessing a project.
    """

    try:
        ref_id = str(UUID(ref))
    except ValueError:
        ref_id = ref
    if project:
        project_id = _project_id(conn, project)
        row = conn.execute(
            "SELECT id, slug, project_id FROM nodes "
            "WHERE project_id = %s AND (slug = %s OR id::text = %s)",
            (str(project_id), ref, ref_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"node {ref!r} not found in project {project!r}")
    else:
        rows = conn.execute(
            "SELECT id, slug, project_id FROM nodes WHERE slug = %s OR id::text = %s ORDER BY id",
            (ref, ref_id),
        ).fetchall()
        if not rows:
            raise ValueError(f"node {ref!r} not found; pass --project to scope the lookup")
        if len(rows) > 1:
            raise ValueError(
                f"node {ref!r} is ambiguous across {len(rows)} projects; pass --project"
            )
        row = rows[0]
    return UUID(str(row["id"])), str(row["slug"]), UUID(str(row["project_id"]))


@app.command("check")
def check(
    project: Annotated[str, typer.Argument(help="Project name or UUID.")],
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Walk the project's graph and report provenance/version findings."""

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project)
        report = check_provenance(conn, project_id)
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json)


@app.command("import-costs")
def import_cost_command(
    file: Annotated[Path, typer.Argument(help="Historical costs.jsonl to import.")],
    project: ProjectOption = None,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Backfill a costs.jsonl into cost_events; re-running imports nothing."""

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project) if project else None
        report = import_costs(file, conn=conn, project_id=project_id)
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json)


@app.command("verify-answer")
def verify_answer_command(
    file: Annotated[Path, typer.Argument(help="Answer JSON file to verify.")],
    project: ProjectOption = None,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Verify a QA answer's claim ids and document_slug citations."""

    try:
        answer: AnswerDocument = load_answer_document(file)
    except (OSError, UnicodeDecodeError, ValueError, TypeError) as exc:
        report = IntegrityReport("answer")
        report.finding(str(exc))
        _finish(report, as_json)

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project) if project else None
        report = verify_answer(conn, answer, project_id=project_id)
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json)


@app.command("contradictions")
def contradictions_command(
    project: Annotated[str, typer.Argument(help="Project name or UUID.")],
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """List recorded contradicts dispositions (read-only)."""

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project)
        report = list_contradictions(conn, project_id)
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json, show_rows=not as_json)


@app.command("freshness")
def freshness_command(
    project: Annotated[str, typer.Argument(help="Project name or UUID.")],
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Mark active pages classified stale as stale (writer lock + audit event).",
        ),
    ] = False,
    thresholds: Annotated[
        str | None,
        typer.Option(
            "--thresholds",
            help=(
                "'fresh,due' minimum scores "
                f"(default {DEFAULT_THRESHOLDS.fresh_min:g},{DEFAULT_THRESHOLDS.due_min:g})."
            ),
        ),
    ] = None,
    volatility: Annotated[
        str,
        typer.Option(
            "--volatility",
            help="hot|warm|cold forces one class for every page; auto uses node types.",
        ),
    ] = "auto",
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Score page freshness and report it (optionally apply stale transitions)."""

    try:
        parsed = DEFAULT_THRESHOLDS if thresholds is None else parse_thresholds(thresholds)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if volatility not in ("auto", "hot", "warm", "cold"):
        typer.echo(
            f"error: unknown volatility {volatility!r}; expected auto, hot, warm or cold", err=True
        )
        raise typer.Exit(2)
    chosen: Volatility | None = None if volatility == "auto" else cast(Volatility, volatility)

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project)
        report = sweep(
            conn,
            project_id,
            thresholds=parsed,
            volatility=chosen,
            apply=apply,
        )
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json)


@app.command("verify")
def verify_command(
    slug: Annotated[str, typer.Argument(help="Node slug (or UUID).")],
    by: Annotated[
        str,
        typer.Option("--by", help="Explicit actor: human:<id> or process:<id> (required)."),
    ],
    note: Annotated[
        str | None, typer.Option("--note", help="Optional note stored on the event.")
    ] = None,
    unverify: Annotated[
        bool, typer.Option("--unverify", help="Record node.unverified instead of node.verified.")
    ] = False,
    at: Annotated[
        str | None, typer.Option("--at", help="ISO-8601 timestamp; defaults to now (UTC).")
    ] = None,
    project: ProjectOption = None,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Record a human/process verification (or its retraction) as an event."""

    try:
        actor = validate_actor(by)
        when = _parse_at(at)
    except (ValueError, TypeError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc

    conn = _connect(dsn)
    try:
        node_id, node_slug, _ = _resolve_node(conn, slug, project)
        writer = record_unverification if unverify else record_verification
        event_id = writer(conn, node_id, actor, when, note)
    except ValueError as exc:
        typer.echo(f"error: {redact(str(exc))}", err=True)
        raise typer.Exit(2) from exc
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()

    payload = {
        "node": node_slug,
        "node_id": str(node_id),
        "event_id": event_id,
        "verified": not unverify,
        "actor": actor,
        "at": when.isoformat(),
        "note": note,
    }
    if as_json:
        typer.echo(json.dumps(payload, sort_keys=True, default=str))
    else:
        state = "unverified" if unverify else "verified"
        typer.echo(f"{state} {node_slug} by {actor} at {when.isoformat()} (event {event_id})")


@app.command("trust")
def trust_command(
    slug: Annotated[str, typer.Argument(help="Node slug (or UUID).")],
    project: ProjectOption = None,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Report the derived trust tier for a page (never stored)."""

    conn = _connect(dsn)
    try:
        node_id, _, project_id = _resolve_node(conn, slug, project)
        view = trust_view(conn, project_id, node_id)
    except ValueError as exc:
        typer.echo(f"error: {redact(str(exc))}", err=True)
        raise typer.Exit(2) from exc
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    if view is None:  # resolved above; kept for the type checker
        typer.echo(f"error: node {slug!r} not found", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps(view.to_dict(), sort_keys=True, default=str))
    else:
        typer.echo(view.render())


@app.command("remove")
def remove_command(
    project: Annotated[str, typer.Argument(help="Project name or UUID.")],
    target: Annotated[
        str,
        typer.Argument(
            help="Document sha256 (or prefix), source URI, filename stem, or citation slug."
        ),
    ],
    mode: Annotated[
        str,
        typer.Option(
            "--mode", "-m", help="Removal mode: tombstone (default), retracted, duplicate."
        ),
    ] = MODE_TOMBSTONE,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Tombstone, retract, or safely remove a duplicate document (no LLM calls)."""

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project)
        report = remove_document(conn, project_id, target, mode)
    except psycopg.Error as exc:
        _db_error(exc)
    except RuntimeError as exc:
        # A rolled-back invariant assertion (e.g. the duplicate post-condition).
        typer.echo(f"error: {redact(str(exc))}", err=True)
        raise typer.Exit(2) from exc
    finally:
        conn.close()
    _finish(report, as_json)


@app.command("leaks")
def leaks_command(
    project: Annotated[str, typer.Argument(help="Project name or UUID.")],
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Read-only leak scan: active pages still citing removed documents."""

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project)
        report = scan_leaks(conn, project_id, flag_retracted=True)
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json)


@app.command("restore")
def restore_command(
    project: Annotated[str, typer.Argument(help="Project name or UUID.")],
    target: Annotated[
        str,
        typer.Argument(
            help="Document sha256 (or prefix), source URI, filename stem, or citation slug."
        ),
    ],
    include_retracted: Annotated[
        bool,
        typer.Option(
            "--include-retracted",
            help="Allow restoring a retracted document (refused by default).",
        ),
    ] = False,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Restore an archived document and replay its removal manifest (no LLM calls)."""

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project)
        report = restore_document(conn, project_id, target, include_retracted=include_retracted)
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json)


@app.command("drill")
def drill_command(
    seed: Annotated[int, typer.Option("--seed", help="Deterministic drill seed.")] = 0,
    keep_db: Annotated[
        bool,
        typer.Option("--keep-db", help="Keep the sandbox database after the run."),
    ] = False,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Run the hand-authored retraction oracle drills and report M6."""

    resolved = dsn or get_settings().db_dsn
    if not resolved:
        typer.echo("error: no database DSN configured; set WIKIMIND_DB or pass --dsn", err=True)
        raise typer.Exit(2)
    try:
        suite, sandbox = run_drills_in_sandbox(resolved, seed=seed, keep_db=keep_db)
    except psycopg.Error as exc:
        _db_error(exc)
    report = IntegrityReport("drill")
    report.set_count("drills", len(suite.all_drills))
    report.set_count("claims", suite.claims_total)
    report.set_count("leaks", suite.leaks_total)
    report.set_count("wrongly_deleted", suite.wrongly_deleted_total)
    report.set_count("m6_total", suite.m6_total)
    report.set_count("llm_calls", suite.llm_calls)
    for drill in suite.all_drills:
        report.set_count(f"drill.{drill.name}.m6", drill.m6)
        for claim in drill.claims:
            if not claim.ok:
                report.finding(
                    f"{drill.name}/{claim.key}: expected {claim.expected}, got {claim.actual}"
                )
    if keep_db:
        report.warning(f"sandbox database kept: {database_name(sandbox)}")
    report.rows = [drill.to_dict() for drill in suite.all_drills]
    _finish(report, as_json, show_rows=False)


@app.command("verify-ledger")
def verify_ledger_command(
    project: ProjectOption = None,
    dsn: DsnOption = None,
    as_json: JsonOption = False,
) -> None:
    """Verify every ledger chain end to end (or one project's chain)."""

    conn = _connect(dsn)
    try:
        project_id = _project_id(conn, project) if project else None
        report = verify_ledger(conn, project_id)
    except psycopg.Error as exc:
        _db_error(exc)
    finally:
        conn.close()
    _finish(report, as_json)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
