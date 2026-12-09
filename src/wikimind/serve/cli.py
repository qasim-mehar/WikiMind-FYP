"""CLI: ``wikimind read ...`` - the read-only projection of one project's wiki.

Every command is project-scoped (``--project`` is required on the group),
opens an autocommit ``dict_row`` connection, and never writes to the
database.  ``--json`` emits the typed read model in a stable shape.

Exit codes: ``0`` success, ``1`` not found (project/node/claim) or a
database read failure, ``2`` usage (bad options, unknown filter values,
ambiguous project, unreachable database).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import psycopg
import typer
from psycopg.rows import dict_row

from ..compile.errors import AmbiguousProjectError, CompileError, ProjectNotFoundError
from ..compile.graph import ProjectRef
from ..config import get_settings, redact
from ..db.connection import connect
from . import api
from .errors import InvalidRequestError, NotFoundError
from .models import ClaimDetail, NodeCard, NodePage, Page, ProjectOverview
from .okf import export_node_okf

app = typer.Typer(
    help="Read compiled wiki pages, claims and graph edges (read-only).",
    no_args_is_help=True,
)

ProjectOption = Annotated[
    str,
    typer.Option("--project", "-p", help="Project name or UUID (required)."),
]
DsnOption = Annotated[
    str | None,
    typer.Option("--dsn", help="Postgres DSN; defaults to WIKIMIND_DB."),
]
JsonOption = Annotated[
    bool,
    typer.Option("--json", help="Emit the typed read model as JSON."),
]
LimitOption = Annotated[
    int,
    typer.Option("--limit", help=f"Page size (default {api.DEFAULT_PAGE_LIMIT}).", min=1),
]
OffsetOption = Annotated[
    int,
    typer.Option("--offset", help="Page offset (default 0).", min=0),
]


@dataclass(frozen=True, slots=True)
class _Options:
    project: str
    dsn: str | None


@dataclass(frozen=True, slots=True)
class OkfExport:
    """Wire shape of ``export-okf --json`` (the file content is on disk)."""

    slug: str
    out: str
    bytes: int


@app.callback()
def _configure(
    ctx: typer.Context,
    project: ProjectOption,
    dsn: DsnOption = None,
) -> None:
    """Stash the shared project/DSN options for the read commands."""

    ctx.obj = _Options(project=project, dsn=dsn)


def _fail(message: object, code: int) -> None:
    typer.echo(f"error: {redact(str(message))}", err=True)
    raise typer.Exit(code)


def _connect(options: _Options) -> tuple[psycopg.Connection, ProjectRef]:
    resolved = options.dsn or get_settings().db_dsn
    if not resolved:
        _fail("no database DSN configured; set WIKIMIND_DB or pass --dsn", 2)
    conn: psycopg.Connection | None = None
    try:
        conn = connect(resolved, row_factory=dict_row, autocommit=True)
        project = api.resolve_project(conn, options.project)
    except typer.Exit:
        raise
    except ProjectNotFoundError as exc:
        _fail(exc, 1)
    except AmbiguousProjectError as exc:
        _fail(exc, 2)
    except CompileError as exc:
        _fail(exc, 2)
    except psycopg.OperationalError as exc:
        _fail(exc, 2)
    except Exception as exc:  # noqa: BLE001 - any connect/config failure is usage-level
        _fail(exc, 2)
    assert conn is not None
    return conn, project


def _run(
    ctx: typer.Context,
    action: Callable[[psycopg.Connection, ProjectRef], object],
    render: Callable[[Any], None],
    as_json: bool,
) -> None:
    """Run one read action with the shared connection and error mapping."""

    options: _Options = ctx.obj
    conn = None
    try:
        conn, project = _connect(options)
        result = action(conn, project)
    except typer.Exit:
        raise
    except NotFoundError as exc:
        _fail(exc, 1)
    except InvalidRequestError as exc:
        _fail(exc, 2)
    except psycopg.Error as exc:
        _fail(exc, 1)
    finally:
        if conn is not None:
            conn.close()
    if as_json:
        typer.echo(json.dumps(_jsonable(result), ensure_ascii=False))
    else:
        render(result)


def _iso_z(value: datetime) -> str:
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    stamp = aware.astimezone(UTC)
    return (
        f"{stamp.year:04d}-{stamp.month:02d}-{stamp.day:02d}"
        f"T{stamp.hour:02d}:{stamp.minute:02d}:{stamp.second:02d}Z"
    )


def _ts(value: datetime | None) -> str:
    return "-" if value is None else _iso_z(value)


def _jsonable(value: object) -> Any:
    """Recursively convert a read model into JSON-stable primitives."""

    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _jsonable(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return _iso_z(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _print_overview(result: ProjectOverview) -> None:
    typer.echo(f"project: {result.project_name} ({result.project_id})")
    typer.echo(
        f"documents: {result.document_count}  claims: {result.claim_count}  "
        f"edges: {result.edge_count}"
    )
    types = ", ".join(f"{key}={n}" for key, n in result.node_counts_by_type.items() if n)
    typer.echo(f"nodes by type: {types or '(none)'}")
    statuses = ", ".join(f"{key}={n}" for key, n in result.node_counts_by_status.items() if n)
    typer.echo(f"nodes by status: {statuses or '(none)'}")
    typer.echo(f"last activity: {_ts(result.last_activity)}")


def _print_card(card: NodeCard) -> None:
    version = "-" if card.current_version is None else str(card.current_version)
    typer.echo(f"slug: {card.slug}")
    typer.echo(
        f"type: {card.node_type}  status: {card.status}  trust: {card.trust}  version: {version}"
    )
    typer.echo(f"title: {card.title}")
    typer.echo(f"description: {card.description}")
    typer.echo(f"claims: {card.claim_count}")
    if card.top_claims:
        typer.echo("top claims:")
        for claim in card.top_claims:
            typer.echo(f"  [{claim.ref}] {claim.text}")
    else:
        typer.echo("top claims: (none)")
    if card.source_documents:
        typer.echo("sources:")
        for source in card.source_documents:
            typer.echo(f"  {source.slug} (sha256: {source.sha256_prefix})")
    else:
        typer.echo("sources: (none)")
    typer.echo(f"updated: {_ts(card.updated_at)}")


def _print_page(page: NodePage) -> None:
    version = "-" if page.current_version is None else str(page.current_version)
    typer.echo(
        f"slug: {page.slug}  type: {page.node_type}  status: {page.status}  version: {version}"
    )
    typer.echo("")
    typer.echo(page.rendered_text or "(no rendered version)")
    if page.claims is not None:
        typer.echo("")
        typer.echo(
            f"claims: {len(page.claims.items)} of {page.claims.total} (offset {page.claims.offset})"
        )
        for claim in page.claims.items:
            position = "-" if claim.position is None else str(claim.position)
            typer.echo(f"  [{claim.ref}] pos={position} {claim.text}  ({claim.document_slug})")
    if page.edges is not None:
        typer.echo("")
        typer.echo(
            f"edges: {len(page.edges.items)} of {page.edges.total} (offset {page.edges.offset})"
        )
        for edge in page.edges.items:
            documents = ", ".join(edge.source_documents) or "none"
            typer.echo(
                f"  {edge.edge_type} {edge.direction} {edge.other_slug}  (sources: {documents})"
            )


def _print_claim(claim: ClaimDetail) -> None:
    typer.echo(f"claim: {claim.claim_id} [{claim.ref}]")
    typer.echo(f"text: {claim.text}")
    typer.echo(f"quote: {claim.anchor_quote}")
    typer.echo(f"document: {claim.document_slug} ({claim.source_uri})")
    typer.echo(f"channel: {claim.channel_kind} #{claim.channel_ordinal} ({claim.channel_id})")
    typer.echo(
        f"citation node: {claim.citation_node_slug}  "
        f"status: {claim.node_status}  trust: {claim.trust}"
    )


def _print_node_list(page: Page[Any]) -> None:
    for item in page.items:
        version = "-" if item.current_version is None else str(item.current_version)
        typer.echo(f"{item.slug}  type={item.node_type}  status={item.status}  v{version}")
    typer.echo(f"({len(page.items)} of {page.total}, offset {page.offset})")


@app.command()
def overview(ctx: typer.Context, as_json: JsonOption = False) -> None:
    """Project-wide counts by node type/status, documents, claims, edges, activity."""

    _run(
        ctx,
        lambda conn, project: api.project_overview(conn, project.id),
        _print_overview,
        as_json,
    )


@app.command()
def card(
    ctx: typer.Context,
    slug: str,
    top_claims: Annotated[
        int,
        typer.Option(
            "--top-claims",
            help=f"Claim snippets on the card (default {api.DEFAULT_TOP_CLAIMS}).",
            min=0,
        ),
    ] = api.DEFAULT_TOP_CLAIMS,
    as_json: JsonOption = False,
) -> None:
    """Progressive-disclosure card for one node slug."""

    _run(
        ctx,
        lambda conn, project: api.node_card(conn, project.id, slug, top_claims=top_claims),
        _print_card,
        as_json,
    )


@app.command()
def page(
    ctx: typer.Context,
    slug: str,
    claims: Annotated[
        bool,
        typer.Option("--claims/--no-claims", help="Include the claim ledger page."),
    ] = True,
    edges: Annotated[
        bool,
        typer.Option("--edges/--no-edges", help="Include the typed edge page."),
    ] = True,
    limit: LimitOption = api.DEFAULT_PAGE_LIMIT,
    offset: OffsetOption = 0,
    as_json: JsonOption = False,
) -> None:
    """Full read of one node: rendered version, claims, edges (paginated)."""

    _run(
        ctx,
        lambda conn, project: api.node_page(
            conn,
            project.id,
            slug,
            include_claims=claims,
            include_edges=edges,
            limit=limit,
            offset=offset,
        ),
        _print_page,
        as_json,
    )


@app.command()
def claim(
    ctx: typer.Context,
    claim_id: Annotated[str, typer.Argument(help="Canonical claim UUID.")],
    as_json: JsonOption = False,
) -> None:
    """One claim with its passage, document, channel and trust signals."""

    _run(
        ctx,
        lambda conn, project: api.claim_detail(conn, project.id, claim_id),
        _print_claim,
        as_json,
    )


@app.command("list")
def list_nodes_cmd(
    ctx: typer.Context,
    node_type: Annotated[
        str | None,
        typer.Option(
            "--type", help="Filter by node type (citation/entity/concept/synthetic/memory)."
        ),
    ] = None,
    status: Annotated[
        str | None,
        typer.Option(
            "--status", help="Filter by node status (active/stale/superseded/archived/retracted)."
        ),
    ] = None,
    limit: LimitOption = api.DEFAULT_PAGE_LIMIT,
    offset: OffsetOption = 0,
    as_json: JsonOption = False,
) -> None:
    """Cheap node listing (no claims), ordered by slug."""

    _run(
        ctx,
        lambda conn, project: api.list_nodes(
            conn,
            project.id,
            node_type=node_type,
            status=status,
            limit=limit,
            offset=offset,
        ),
        _print_node_list,
        as_json,
    )


@app.command("export-okf")
def export_okf(
    ctx: typer.Context,
    slug: str,
    out: Annotated[Path, typer.Option("--out", help="Destination concept file path.")],
    as_json: JsonOption = False,
) -> None:
    """Export one node as an OKF v0.2 concept file."""

    options: _Options = ctx.obj
    conn = None
    try:
        conn, project = _connect(options)
        text = export_node_okf(conn, project.id, slug)
    except typer.Exit:
        raise
    except NotFoundError as exc:
        _fail(exc, 1)
    except InvalidRequestError as exc:
        _fail(exc, 2)
    except psycopg.Error as exc:
        _fail(exc, 1)
    finally:
        if conn is not None:
            conn.close()
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except OSError as exc:
        _fail(exc, 2)
    payload = OkfExport(slug=slug, out=str(out), bytes=len(text.encode("utf-8")))
    if as_json:
        typer.echo(json.dumps(_jsonable(payload), ensure_ascii=False))
    else:
        typer.echo(f"wrote {payload.out} ({payload.bytes} bytes)")


def main() -> None:
    """Run the read command standalone."""

    app()


if __name__ == "__main__":
    main()
