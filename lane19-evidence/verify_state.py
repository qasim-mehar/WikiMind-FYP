"""Read-only verification of the Lane 19 sandbox state.

No LLM calls, no writes. Used (a) before the first API call of the resumed
session, to confirm the 2/6-units / 23-claims state from the halt report, and
(b) at the end, to record the final sandbox counts.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from psycopg import connect
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wikimind.config import load_dotenv  # noqa: E402
from wikimind.db.connection import with_dbname  # noqa: E402

SANDBOX = "wikimind_l19_sandbox"
PROJECT = "lane19-probe"
TABLES = (
    "documents",
    "channels",
    "claims",
    "nodes",
    "edges",
    "node_versions",
    "embeddings",
    "compile_units",
    "compile_runs",
    "ledger_blocks",
    "events",
    "cost_events",
)


def main() -> None:
    load_dotenv(ROOT / ".env")
    base = os.environ["WIKIMIND_DB"]
    params = conninfo_to_dict(with_dbname(base, SANDBOX))
    password = params.pop("password", None)
    if password:
        os.environ["PGPASSWORD"] = password
    with connect(make_conninfo(**params), row_factory=dict_row, connect_timeout=5) as conn:
        project = conn.execute(
            "SELECT id, name FROM projects WHERE name = %s", (PROJECT,)
        ).fetchone()
        if project is None:
            raise SystemExit(f"sandbox project {PROJECT!r} not found")
        pid = project["id"]
        counts = {
            table: int(
                conn.execute(
                    f"SELECT count(*) AS n FROM {table} WHERE project_id = %s",  # noqa: S608
                    (pid,),
                ).fetchone()["n"]
            )
            for table in TABLES
            if table not in {"compile_runs", "events", "cost_events"}
        }
        units = conn.execute(
            """
            SELECT d.source_uri, cu.channel_id, cu.compile_version, cu.compiled_at
            FROM compile_units cu
            JOIN documents d ON d.id = cu.document_id AND d.project_id = cu.project_id
            WHERE cu.project_id = %s
            ORDER BY d.source_uri, cu.channel_id
            """,
            (pid,),
        ).fetchall()
        print(f"sandbox={SANDBOX} project={project['name']}")
        for table, value in counts.items():
            print(f"  {table}={value}")
        print(f"  compiled_units={len(units)} (channels: {sorted({u['channel_id'] for u in units})})")
        for unit in units:
            print(
                f"    unit {unit['source_uri']} channel={unit['channel_id']} "
                f"version={unit['compile_version']} compiled_at={unit['compiled_at']}"
            )


if __name__ == "__main__":
    main()
