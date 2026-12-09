"""Node-level OKF v0.2 concept export.

Reuses the conventions of :mod:`wikimind.chat.okf_export` without editing it:
hand-rolled YAML where every scalar is JSON text (valid YAML double-quoted
syntax) and collections are JSON flow collections, keys are
``lower_snake_case``, and no float ever reaches the frontmatter ("signals,
not scores").  The spec version is pinned by importing
:data:`~wikimind.chat.okf_export.OKF_SPEC_VERSION` from that module; the
small formatting helpers are kept local because the chat module's are
private and P12 forbids editing it.

One concept file is ``frontmatter + blank line + body``, exactly like the
chat bundle's concept files.  ``generated.at`` is the node's stored
``created_at`` (never wall-clock), so exporting the same rows twice yields
the same bytes.  ``verified`` is never emitted and no confidence value is
ever written: the implemented schema stores no verification state.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

import psycopg

from ..chat.okf_export import OKF_SPEC_VERSION
from ..qa.pipeline import document_slug
from ..qa.prompts import claim_ref
from .api import (
    _attached_claims,
    _edge_provenance,
    _edge_rows,
    _node_row,
    _require_project,
    _source_rows,
    _val,
    derive_description,
    derive_title,
)

GENERATED_BY = "wikimind-serve/none"

__all__ = ["GENERATED_BY", "OKF_SPEC_VERSION", "export_node_okf"]


def _iso_z(value: datetime) -> str:
    """ISO 8601 UTC with an explicit ``Z`` offset (OKF SPEC §5)."""

    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    stamp = aware.astimezone(UTC)
    return (
        f"{stamp.year:04d}-{stamp.month:02d}-{stamp.day:02d}"
        f"T{stamp.hour:02d}:{stamp.minute:02d}:{stamp.second:02d}Z"
    )


def _yaml_scalar(value: object) -> str:
    """One YAML scalar/collection: JSON text is valid YAML (as in chat)."""

    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        raise TypeError("OKF frontmatter never carries floats (signals, not scores)")
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=True)
    return json.dumps(str(value), ensure_ascii=True)


def _frontmatter(pairs: list[tuple[str, object]]) -> str:
    lines = ["---"]
    lines.extend(f"{key}: {_yaml_scalar(value)}" for key, value in pairs)
    lines.append("---")
    return "\n".join(lines)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def export_node_okf(conn: psycopg.Connection, project_id: UUID, slug: str) -> str:
    """Render one node as an OKF v0.2 concept file string.

    Frontmatter carries ``type`` (the node type), the derived ``title`` and
    ``description``, the stored ``status``, ``generated`` (actor + stored
    timestamp) and ``sources`` (one ``{id, resource, title}`` entry per
    supporting document, ``resource`` being that document's ``source_uri``).
    The body is the current rendered version followed by the complete claim
    ledger and typed edges with their provenance.  Raises
    :class:`~wikimind.serve.errors.NotFoundError` for an unknown slug.
    """

    _require_project(conn, project_id)
    row = _node_row(conn, project_id, slug)
    node_id = UUID(str(_val(row, "id", 0)))
    node_type = str(_val(row, "node_type", 2))
    status = str(_val(row, "status", 3))
    created_at = _val(row, "created_at", 4)
    rendered = _val(row, "rendered_text", 6)
    title = derive_title(slug)

    claim_rows, _ = _attached_claims(conn, project_id, node_id, limit=None)
    claim_texts = [str(_val(claim, "text", 1)) for claim in claim_rows]
    source_rows = _source_rows(conn, project_id, node_id)
    edge_rows, _ = _edge_rows(conn, project_id, node_id, limit=None)
    edge_ids = [UUID(str(_val(edge, "id", 0))) for edge in edge_rows]
    provenance = _edge_provenance(conn, project_id, edge_ids)

    sources = []
    used_ids: set[str] = set()
    for source in source_rows:
        source_uri = str(_val(source, "source_uri", 0))
        slug = document_slug(source_uri)
        entry_id = slug
        suffix = 2
        while entry_id in used_ids:  # two documents can share a filename stem
            entry_id = f"{slug}-{suffix}"
            suffix += 1
        used_ids.add(entry_id)
        sources.append({"id": entry_id, "resource": source_uri, "title": slug})
    frontmatter = _frontmatter(
        [
            ("type", node_type),
            ("title", title),
            ("description", derive_description(claim_texts, fallback=title)),
            ("status", status),
            ("generated", {"by": GENERATED_BY, "at": _iso_z(created_at)}),
            ("sources", sources),
        ]
    )

    lines = [f"# {title}", "", str(rendered) if rendered is not None else "(no rendered version)"]
    lines.extend(["", "## Claims", ""])
    if claim_rows:
        lines.extend(
            f"- [{claim_ref(UUID(str(_val(claim, 'id', 0))))}] "
            f"{_one_line(str(_val(claim, 'text', 1)))} "
            f"(source: {document_slug(str(_val(claim, 'source_uri', 2)))})"
            for claim in claim_rows
        )
    else:
        lines.append("- (none)")
    lines.extend(["", "## Edges", ""])
    if edge_rows:
        for edge, edge_id in zip(edge_rows, edge_ids, strict=True):
            _claim_ids, documents = provenance.get(edge_id, ((), ()))
            lines.append(
                f"- {_val(edge, 'edge_type', 1)} "
                f"{_val(edge, 'direction', 2)} {_val(edge, 'other_slug', 3)} "
                f"(sources: {', '.join(documents) if documents else 'none'})"
            )
    else:
        lines.append("- (none)")
    return f"{frontmatter}\n\n" + "\n".join(lines) + "\n"
