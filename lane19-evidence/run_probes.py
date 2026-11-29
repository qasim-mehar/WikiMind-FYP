"""Run the frozen Lane 19 reasoning probes against the sandbox.

Usage:
    python lane19-evidence/run_probes.py --arm baseline
    python lane19-evidence/run_probes.py --arm post

Only the ``post`` arm passes ``reasoning_loop=True``; the ``baseline`` arm calls
``answer_question`` with its original signature and behaviour. Both arms use the
same frozen questions, same clients, same sandbox, and the same deterministic
grader. Calls are sequential. A 429 is retried once after 60 s; a second one
aborts the arm with partial results preserved.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from psycopg import connect
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wikimind.compile.graph import resolve_project
from wikimind.config import load_dotenv
from wikimind.db.connection import with_dbname
from wikimind.integrity.costs import build_meter
from wikimind.llm.embedder import SentenceTransformerEmbedder
from wikimind.llm.errors import RetryExhaustedError
from wikimind.llm.gemini import GeminiClient
from wikimind.qa.errors import AnswerGenerationError
from wikimind.qa.pipeline import QA_BASE_DELAY, QA_TIMEOUT_S, answer_question
from wikimind.qa.prompts import CALL_SITE_EMBED

SANDBOX = "wikimind_l19_sandbox"
PROJECT = "lane19-probe"
LEDGER = ROOT / "lane19-costs.jsonl"
PROBES = ROOT / "lane19-evidence" / "probes.json"
ANSWERS = ROOT / "lane19-evidence" / "answers"
INSUFFICIENCY_MARKERS = (
    "insufficient",
    "not enough",
    "cannot",
    "can't",
    "no information",
    "does not contain",
    "do not contain",
    "no claim",
    "unknown",
    "not provided",
    "not mention",
    "not state",
)
NUMBER_WORDS = {
    "0": "zero",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
    "10": "ten",
    "11": "eleven",
    "12": "twelve",
    "18": "eighteen",
    "107": "one hundred seven",
}
TRANSIENT_RETRY_WAIT_S = 20.0


def matches(expect: str, answer: str) -> bool:
    if re.fullmatch(r"\d+", expect):
        digit_form = re.search(rf"(?<!\d){expect}(?!\d)", answer, re.IGNORECASE) is not None
        word = NUMBER_WORDS.get(expect)
        word_form = (
            re.search(rf"(?<!\w){word}(?!\w)", answer, re.IGNORECASE) is not None if word else False
        )
        return digit_form or word_form
    return expect.lower() in answer.lower()


def grade(probe: dict[str, Any], answer: str, sufficient: bool) -> tuple[str, list[str]]:
    failures: list[str] = []
    for expect in probe.get("expect", []):
        if not matches(expect, answer):
            failures.append(f"missing:{expect}")
    for pattern in probe.get("forbid", []):
        if re.search(pattern, answer, re.IGNORECASE):
            failures.append(f"forbidden:{pattern}")
    if probe.get("insufficient"):
        if sufficient:
            failures.append("sufficient=true")
        lowered = answer.lower()
        if not any(marker in lowered for marker in INSUFFICIENCY_MARKERS):
            failures.append("no-insufficiency-phrase")
    return ("PASS" if not failures else "FAIL"), failures


def connect_sandbox() -> Any:
    load_dotenv(ROOT / ".env")
    os.environ.pop("WIKIMIND_COST_DB_MIRROR", None)
    params = conninfo_to_dict(with_dbname(os.environ["WIKIMIND_DB"], SANDBOX))
    password = params.pop("password", None)
    if password:
        os.environ["PGPASSWORD"] = password
    return connect(
        make_conninfo(**params), row_factory=dict_row, autocommit=True, connect_timeout=5
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arm", choices=("baseline", "post"), required=True)
    args = parser.parse_args()
    arm = args.arm

    ANSWERS.mkdir(parents=True, exist_ok=True)
    probes = json.loads(PROBES.read_text(encoding="utf-8"))["probes"]
    out_path = ROOT / "lane19-evidence" / f"probe-{arm}.jsonl"
    out_path.write_text("", encoding="utf-8")

    conn = connect_sandbox()
    try:
        project = resolve_project(conn, PROJECT)
        meter = build_meter(LEDGER)
        embedder = SentenceTransformerEmbedder(meter=meter, call_site=CALL_SITE_EMBED)
        drafter = GeminiClient(
            meter=meter,
            temperature=0.0,
            base_delay=QA_BASE_DELAY,
            timeout=QA_TIMEOUT_S,
        )

        results: list[dict[str, Any]] = []
        for probe in probes:
            before_events = len(meter.events)
            started = time.perf_counter()
            record: dict[str, Any] = {
                "id": probe["id"],
                "category": probe["category"],
                "question": probe["question"],
                "expect": probe.get("expect", []),
                "arm": arm,
            }
            try:
                for attempt in (1, 2):
                    try:
                        kwargs: dict[str, Any] = {}
                        if arm == "post":
                            kwargs["reasoning_loop"] = True
                        result = answer_question(
                            conn,
                            project.id,
                            probe["question"],
                            embedder=embedder,
                            drafter=drafter,
                            meter=meter,
                            **kwargs,
                        )
                        break
                    except (RetryExhaustedError, AnswerGenerationError) as exc:
                        message = str(exc)
                        print(
                            f"{probe['id']} attempt {attempt} provider failure: {message[:200]}",
                            flush=True,
                        )
                        if attempt == 2:
                            raise
                        is_429 = isinstance(exc, RetryExhaustedError) and "429" in message
                        wait_s = 60.0 if is_429 else TRANSIENT_RETRY_WAIT_S
                        print(
                            f"waiting {wait_s:.0f} s before the single permitted retry", flush=True
                        )
                        time.sleep(wait_s)
                verdict, failures = grade(probe, result.answer, result.sufficient)
                record.update(
                    {
                        "answer": result.answer,
                        "sufficient": result.sufficient,
                        "citations": [
                            {"claim_id": str(c.claim_id), "document_slug": c.document_slug}
                            for c in result.citations
                        ],
                        "claims_seen": len(result.claims),
                        "seeds": len(result.seeds),
                        "truncated": result.truncated,
                        "unverified_removed": result.unverified_removed,
                        "verdict": verdict,
                        "failures": failures,
                        "ledger_events": len(meter.events) - before_events,
                        "wall_time_s": round(time.perf_counter() - started, 3),
                    }
                )
                (ANSWERS / f"{probe['id']}.{arm}.txt").write_text(
                    f"question: {probe['question']}\nanswer: {result.answer}\n"
                    f"sufficient: {str(result.sufficient).lower()}\n"
                    f"verdict: {verdict}\nfailures: {', '.join(failures)}\n",
                    encoding="utf-8",
                )
                print(
                    f"{probe['id']} {probe['category']:<11} {verdict} "
                    f"({', '.join(failures) if failures else 'ok'})",
                    flush=True,
                )
            except Exception as exc:  # noqa: BLE001
                record.update(
                    {
                        "answer": "",
                        "verdict": "ERROR",
                        "failures": [f"{type(exc).__name__}: {str(exc)[:300]}"],
                    }
                )
                print(f"{probe['id']} ERROR {type(exc).__name__}: {str(exc)[:200]}", flush=True)
                if isinstance(exc, RetryExhaustedError):
                    with out_path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                    print("SECOND CONSECUTIVE FAILURE — STOP (card throttle)", flush=True)
                    return 3
            with out_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            results.append(record)

        total = len(results)
        passed = sum(1 for r in results if r["verdict"] == "PASS")
        failed = sum(1 for r in results if r["verdict"] == "FAIL")
        errored = sum(1 for r in results if r["verdict"] == "ERROR")
        print(
            f"ARM {arm}: total={total} PASS={passed} FAIL={failed} ERROR={errored} "
            f"accuracy={passed / total if total else 0:.3f}",
            flush=True,
        )
        by_category: dict[str, Counter[str]] = {}
        for record in results:
            by_category.setdefault(record["category"], Counter())[record["verdict"]] += 1
        for category in sorted(by_category):
            counter = by_category[category]
            print(
                f"  {category:<11} PASS={counter['PASS']} FAIL={counter['FAIL']} ERROR={counter['ERROR']}"
            )
        print(f"arm_shadow_usd={sum(r.get('ledger_events', 0) for r in results)} events tracked")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
