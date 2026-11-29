"""Resume the Lane 19 sandbox compile from the 2/6-unit halt state.

Card rules implemented here:
  * never recompile committed units (compile_project short-circuits them);
  * sequential calls only (the pipeline is sequential), with a 1 s pace;
  * the judge wrapper forces ONE provider attempt per call, so a 429 is not
    multiplied by the client's default 3-attempt internal retry;
  * on a 429: wait 60 s and retry once; on a second consecutive 429 STOP;
  * every call is metered to the isolated lane ledger.

The sandbox is the only database touched; wikimind_live_l3 is never referenced.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

from psycopg import connect
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wikimind.compile.graph import list_projects  # noqa: E402
from wikimind.compile.pipeline import compile_project  # noqa: E402
from wikimind.config import load_dotenv  # noqa: E402
from wikimind.db.connection import with_dbname  # noqa: E402
from wikimind.integrity.costs import build_meter  # noqa: E402
from wikimind.llm.errors import RetryExhaustedError  # noqa: E402
from wikimind.llm.gemini import GeminiClient  # noqa: E402
from wikimind.llm.judge import JudgeClient  # noqa: E402

SANDBOX = "wikimind_l19_sandbox"
PROJECT = "lane19-probe"
LEDGER = ROOT / "lane19-costs.jsonl"
LOG = ROOT / "lane19-evidence" / "resume-compile.log"
EXPECTED_UNITS = 2
EXPECTED_CLAIMS = 23

LOG.write_text("", encoding="utf-8")


def log(message: str) -> None:
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


class SingleAttemptJudge:
    """Proxy that caps the judge's internal retries at one provider request."""

    def __init__(self, inner: JudgeClient) -> None:
        self._inner = inner

    def complete(self, **kwargs: Any) -> Any:
        kwargs["max_retries"] = 1
        return self._inner.complete(**kwargs)


def connect_sandbox() -> Any:
    load_dotenv(ROOT / ".env")
    base = os.environ["WIKIMIND_DB"]
    params = conninfo_to_dict(with_dbname(base, SANDBOX))
    password = params.pop("password", None)
    if password:
        os.environ["PGPASSWORD"] = password
    return connect(make_conninfo(**params), row_factory=dict_row, autocommit=True, connect_timeout=5)


def state(conn: Any) -> tuple[int, int]:
    project = next(p for p in list_projects(conn) if p.name == PROJECT)
    units = int(
        conn.execute(
            "SELECT count(*) AS n FROM compile_units WHERE project_id = %s", (project.id,)
        ).fetchone()["n"]
    )
    claims = int(
        conn.execute(
            "SELECT count(*) AS n FROM claims WHERE project_id = %s", (project.id,)
        ).fetchone()["n"]
    )
    return units, claims


def main() -> int:
    os.environ.pop("WIKIMIND_COST_DB_MIRROR", None)
    os.environ["WIKIMIND_LIVE"] = "1"

    conn = connect_sandbox()
    try:
        units, claims = state(conn)
        log(f"pre-state: units={units} claims={claims}")
        if (units, claims) != (EXPECTED_UNITS, EXPECTED_CLAIMS):
            log("INCONSISTENT SANDBOX STATE — stopping without an API call")
            return 4

        from wikimind.compile.graph import resolve_project

        project = resolve_project(conn, PROJECT)
        for attempt in (1, 2):
            meter = build_meter(LEDGER)
            try:
                log(f"compile attempt {attempt} starting (only pending units)")
                result = compile_project(
                    conn,
                    project=project,
                    drafter=GeminiClient(meter=meter, temperature=0.0),
                    judge=SingleAttemptJudge(JudgeClient(meter=meter, temperature=0.0)),
                    min_score=0,
                    delay=1.0,
                    meter=meter,
                )
                log(
                    f"compile status={result.status} units_seen={result.stats.units_seen} "
                    f"claims_committed={result.stats.claims_committed} "
                    f"judge_rejected={result.stats.judge_rejected} "
                    f"run_cost=${result.run_cost_usd:.12f}"
                )
                break
            except RetryExhaustedError as exc:
                message = str(exc).replace("\n", " ")
                log(f"attempt {attempt} provider failure: {message[:600]}")
                is_429 = "429" in message
                if attempt == 2:
                    log("SECOND CONSECUTIVE FAILURE — STOP (card throttle)")
                    return 3
                log("waiting 60 s before the single permitted retry")
                time.sleep(60)
        else:
            log("no successful compile attempt")
            return 3

        units, claims = state(conn)
        log(f"post-state: units={units} claims={claims}")
        log("RESUME-COMPILE-DONE")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
