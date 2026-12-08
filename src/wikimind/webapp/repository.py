"""Read-only project-scoped queries for the interface.

Every query is filtered by the resolved project id. Nothing in this module
writes to the database, so the Documents and citation pages are safe to call
while a compile job holds the project writer lock.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from ..compile.graph import resolve_project
from ..db.connection import connect
from ..qa.pipeline import document_slug
from ..qa.prompts import claim_ref
from .config import WebConfig
from .models import (
    ClaimDetail,
    CorpusClaim,
    CorpusNode,
    CorpusSnapshot,
    DocumentSummary,
    SelectableFile,
)

_SELECTABLE_SUFFIXES = frozenset({".txt", ".md", ".markdown", ".pdf"})


def _title_and_description(rendered: str | None, slug: str) -> tuple[str, str]:
    """Best-effort page title/description from a node's rendered markdown.

    Nodes have no title column: the rendered version is the only text, so a
    heading becomes the title and the first prose line the description.
    """

    if not rendered:
        return slug, ""
    title = slug
    description = ""
    for line in rendered.splitlines():
        stripped = line.strip()
        if not stripped or stripped == "---":
            continue
        if stripped.startswith("#"):
            if title == slug:
                title = stripped.lstrip("#").strip() or slug
            continue
        if stripped.split(":", 1)[0] in {
            "id",
            "type",
            "title",
            "description",
            "tags",
            "sources",
            "generated",
            "verified",
            "status",
            "stale_after",
        }:
            continue
        description = stripped[:200]
        break
    return title, description


class Repository(Protocol):
    """The reading surface the pages depend on (easy to fake in tests)."""

    def list_documents(self) -> list[DocumentSummary]: ...

    def claim_detail(self, claim_id: str) -> ClaimDetail | None: ...

    def selectable_files(self) -> list[SelectableFile]: ...

    def corpus(self) -> CorpusSnapshot: ...


class SqlRepository:
    """Postgres implementation of :class:`Repository`."""

    def __init__(self, config: WebConfig) -> None:
        self.config = config

    def _connection(self) -> psycopg.Connection:
        return connect(self.config.db_dsn, row_factory=dict_row, autocommit=True)

    def list_documents(self) -> list[DocumentSummary]:
        with self._connection() as conn:
            project = resolve_project(conn, self.config.project_ref)
            rows = conn.execute(
                """
                SELECT d.id, d.sha256, d.source_uri, d.parser, d.ingested_at,
                       (SELECT count(*) FROM claims c
                         WHERE c.project_id = d.project_id AND c.document_id = d.id)
                       AS claim_count
                FROM documents d
                WHERE d.project_id = %s
                ORDER BY d.source_uri, d.id
                """,
                (project.id,),
            ).fetchall()
        return [
            DocumentSummary(
                id=str(row["id"]),
                title=Path(str(row["source_uri"]).replace("\\", "/")).stem,
                slug=document_slug(str(row["source_uri"])),
                claim_count=int(row["claim_count"]),
                sha256=str(row["sha256"]),
                source_uri=str(row["source_uri"]),
                parser=str(row["parser"]),
                added_at=row["ingested_at"],
            )
            for row in rows
        ]

    def claim_detail(self, claim_id: str) -> ClaimDetail | None:
        try:
            canonical = UUID(claim_id)
        except ValueError:
            return None
        with self._connection() as conn:
            project = resolve_project(conn, self.config.project_ref)
            row = conn.execute(
                """
                SELECT c.id, c.text, c.anchor_quote, d.source_uri, n.status
                FROM claims c
                JOIN documents d
                  ON d.id = c.document_id AND d.project_id = c.project_id
                JOIN nodes n
                  ON n.id = c.citation_node_id AND n.project_id = c.project_id
                WHERE c.project_id = %s AND c.id = %s
                """,
                (project.id, canonical),
            ).fetchone()
        if row is None:
            return None
        source_uri = str(row["source_uri"])
        return ClaimDetail(
            claim_id=str(row["id"]),
            ref=claim_ref(canonical),
            text=str(row["text"]),
            anchor_quote=str(row["anchor_quote"]),
            document_slug=document_slug(source_uri),
            document_title=Path(source_uri.replace("\\", "/")).stem,
            source_uri=source_uri,
            status=str(row["status"]),
        )

    def corpus(self) -> CorpusSnapshot:
        """Read-only projection: documents, claims, and non-memory nodes with edges."""

        documents = self.list_documents()
        with self._connection() as conn:
            project = resolve_project(conn, self.config.project_ref)
            claim_rows = conn.execute(
                """
                SELECT c.id, c.text, c.anchor_quote, d.source_uri, n.status
                FROM claims c
                JOIN documents d
                  ON d.id = c.document_id AND d.project_id = c.project_id
                JOIN nodes n
                  ON n.id = c.citation_node_id AND n.project_id = c.project_id
                WHERE c.project_id = %s
                ORDER BY c.id
                """,
                (project.id,),
            ).fetchall()
            node_rows = conn.execute(
                """
                SELECT n.id, n.slug, n.node_type, v.rendered_text
                FROM nodes n
                LEFT JOIN node_versions v
                  ON v.id = n.current_version_id AND v.project_id = n.project_id
                WHERE n.project_id = %s AND n.node_type <> 'memory'
                ORDER BY n.slug
                """,
                (project.id,),
            ).fetchall()
            source_rows = conn.execute(
                """
                SELECT ns.node_id, d.source_uri
                FROM node_sources ns
                JOIN documents d ON d.id = ns.document_id AND d.project_id = ns.project_id
                WHERE ns.project_id = %s
                ORDER BY d.source_uri
                """,
                (project.id,),
            ).fetchall()
            edge_rows = conn.execute(
                """
                SELECT src.slug AS src_slug, dst.slug AS dst_slug, e.edge_type
                FROM edges e
                JOIN nodes src ON src.id = e.src_node AND src.project_id = e.project_id
                JOIN nodes dst ON dst.id = e.dst_node AND dst.project_id = e.project_id
                WHERE e.project_id = %s
                ORDER BY src.slug, e.edge_type, dst.slug
                """,
                (project.id,),
            ).fetchall()

        claims = []
        for row in claim_rows:
            source_uri = str(row["source_uri"])
            claim_uuid = row["id"]
            claims.append(
                CorpusClaim(
                    id=str(claim_uuid),
                    ref=claim_ref(claim_uuid),
                    text=str(row["text"]),
                    anchor_quote=str(row["anchor_quote"]),
                    document_slug=document_slug(source_uri),
                    document_title=Path(source_uri.replace("\\", "/")).stem,
                    source_uri=source_uri,
                    node_status=str(row["status"]),
                )
            )

        slugs_by_node: dict[object, list[str]] = {}
        for row in source_rows:
            slugs_by_node.setdefault(row["node_id"], []).append(
                document_slug(str(row["source_uri"]))
            )
        edges_by_src: dict[str, list[tuple[str, str]]] = {}
        for row in edge_rows:
            edges_by_src.setdefault(str(row["src_slug"]), []).append(
                (str(row["dst_slug"]), str(row["edge_type"]))
            )
        nodes = []
        for row in node_rows:
            title, description = _title_and_description(row["rendered_text"], str(row["slug"]))
            nodes.append(
                CorpusNode(
                    id=str(row["id"]),
                    slug=str(row["slug"]),
                    title=title,
                    node_type=str(row["node_type"]),
                    description=description,
                    document_slugs=tuple(sorted(set(slugs_by_node.get(row["id"], [])))),
                    edges=tuple(edges_by_src.get(str(row["slug"]), [])),
                )
            )
        return CorpusSnapshot(
            project=project.name,
            documents=tuple(documents),
            claims=tuple(claims),
            nodes=tuple(nodes),
        )

    def selectable_files(self) -> list[SelectableFile]:
        """Files already in the sandbox upload directory, newest name last."""

        directory = self.config.upload_dir
        if not directory.is_dir():
            return []
        files = [
            SelectableFile(path=path, name=path.name, size=path.stat().st_size)
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in _SELECTABLE_SUFFIXES
        ]
        return sorted(files, key=lambda item: item.name)
