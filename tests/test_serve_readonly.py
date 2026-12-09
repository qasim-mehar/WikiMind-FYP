"""Serve is read-only: statement-level and transaction-level enforcement.

Two independent proofs:

* a recording connection wrapper asserts every statement the serve library
  issues starts with ``SELECT`` (or ``WITH``);
* the whole surface runs against a Postgres connection opened with
  ``default_transaction_read_only=on``, where any write raises
  ``ReadOnlySqlTransaction``.

Seeding uses its own autocommit connection: the canonical project resolver
(and therefore the read surface) expects a ``dict_row`` connection, while the
seed helpers use positional rows.
"""

from __future__ import annotations

import re
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from test_serve_api import ENTITY_SLUG, seed_graph

from wikimind.serve import api
from wikimind.serve.okf import export_node_okf

_ALLOWED = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)


class _RecordingConnection:
    """Proxy that records every statement before delegating."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn
        self.statements: list[str] = []

    def execute(self, sql: str, params: object = None):
        self.statements.append(sql)
        return self._conn.execute(sql, params)

    def __getattr__(self, name: str):
        return getattr(self._conn, name)


def _exercise(conn: psycopg.Connection, project_id, entity_slug: str, claim_id) -> None:
    """Call every public read function once."""

    api.resolve_project(conn, str(project_id))
    api.project_overview(conn, project_id)
    api.node_card(conn, project_id, entity_slug)
    api.node_page(conn, project_id, entity_slug)
    api.node_page(conn, project_id, entity_slug, include_claims=False, include_edges=False)
    api.claim_detail(conn, project_id, claim_id)
    api.list_nodes(conn, project_id)
    api.list_nodes(conn, project_id, node_type="entity", status="active", limit=1, offset=0)
    export_node_okf(conn, project_id, entity_slug)


def test_serve_issues_only_select_statements(test_dsn):
    with psycopg.connect(test_dsn, autocommit=True) as seed_conn:
        graph = seed_graph(seed_conn, name=f"readonly-sql-{uuid4().hex[:8]}")

    with psycopg.connect(test_dsn, row_factory=dict_row, autocommit=True) as conn:
        recorder = _RecordingConnection(conn)
        _exercise(recorder, graph.project_id, ENTITY_SLUG, graph.claims[0])

    assert recorder.statements
    for statement in recorder.statements:
        assert _ALLOWED.match(statement), f"non-read statement issued: {statement!r}"


def test_serve_runs_on_a_read_only_connection(test_dsn):
    with psycopg.connect(test_dsn, autocommit=True) as seed_conn:
        graph = seed_graph(seed_conn, name=f"readonly-txn-{uuid4().hex[:8]}")

    with psycopg.connect(
        test_dsn,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on",
    ) as read_only_conn:
        # Any INSERT/UPDATE/DELETE here would raise ReadOnlySqlTransaction.
        _exercise(read_only_conn, graph.project_id, ENTITY_SLUG, graph.claims[0])
