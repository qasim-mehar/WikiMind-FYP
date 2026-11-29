"""Embed the Lane 19 sandbox node versions into the isolated cost ledger.

Reads the DSN from .env, derives the sandbox database name in-process (no DSN
on a command line or in a log), and writes only to wikimind_l19_sandbox.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from psycopg import connect
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wikimind.config import load_dotenv  # noqa: E402
from wikimind.db.connection import with_dbname  # noqa: E402
from wikimind.index.indexer import INDEX_CALL_SITE, index_project, resolve_project  # noqa: E402
from wikimind.integrity.costs import build_meter  # noqa: E402
from wikimind.llm.embedder import SentenceTransformerEmbedder  # noqa: E402

SANDBOX = "wikimind_l19_sandbox"
PROJECT = "lane19-probe"
LEDGER = ROOT / "lane19-costs.jsonl"


def main() -> None:
    load_dotenv(ROOT / ".env")
    os.environ.pop("WIKIMIND_COST_DB_MIRROR", None)
    params = conninfo_to_dict(with_dbname(os.environ["WIKIMIND_DB"], SANDBOX))
    password = params.pop("password", None)
    if password:
        os.environ["PGPASSWORD"] = password
    with connect(make_conninfo(**params), autocommit=True, connect_timeout=5) as conn:
        project = resolve_project(conn, PROJECT)
        meter = build_meter(LEDGER)
        embedder = SentenceTransformerEmbedder(meter=meter, call_site=INDEX_CALL_SITE)
        result = index_project(conn, project.id, embedder)
        print(
            f"node_versions: {result.total} total, {result.embedded} embedded, "
            f"{result.skipped} skipped; shadow=${meter.total_shadow_cost_usd:.12f}"
        )


if __name__ == "__main__":
    main()
