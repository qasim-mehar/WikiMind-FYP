"""Print the Lane 19 sandbox claims grouped by source document (read-only)."""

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


def main() -> None:
    load_dotenv(ROOT / ".env")
    params = conninfo_to_dict(with_dbname(os.environ["WIKIMIND_DB"], SANDBOX))
    password = params.pop("password", None)
    if password:
        os.environ["PGPASSWORD"] = password
    with connect(make_conninfo(**params), row_factory=dict_row, connect_timeout=5) as conn:
        pid = conn.execute(
            "SELECT id FROM projects WHERE name = %s", (PROJECT,)
        ).fetchone()["id"]
        rows = conn.execute(
            """
            SELECT d.source_uri, c.text
            FROM claims c
            JOIN documents d ON d.id = c.document_id AND d.project_id = c.project_id
            WHERE c.project_id = %s
            ORDER BY d.source_uri, c.id
            """,
            (pid,),
        ).fetchall()
        current = None
        for row in rows:
            if row["source_uri"] != current:
                current = row["source_uri"]
                print(f"\n[{current}]")
            print(f"  {row['text']}")


if __name__ == "__main__":
    main()
