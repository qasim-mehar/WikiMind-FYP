"""Run the pinned qa-entail-v1 judge over the calibration sample (metered).

Every call goes through ``JudgeClient`` and is recorded in
``qa-entail-evidence/judge_costs.jsonl`` (shadow-priced at the paid twin per
Ruling 11). The anchor gate is relaxed to 0.0 so the judge also sees the pairs
the production lexical guard would reject; ``calibrate.py`` derives the gated
policy column from the recorded guard result. A rate limit or transport error is
recorded as UNVERIFIABLE and the run continues (fail closed, never abort).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from uuid import UUID

from wikimind.config import load_dotenv
from wikimind.llm.cost import CostMeter, JsonlCostSink
from wikimind.llm.judge import JudgeClient
from wikimind.prices import JUDGE_MODEL
from wikimind.qa.entail import (
    ClaimEvidence,
    SupportPolicy,
    SupportTarget,
    check_support,
)

EV = Path(__file__).resolve().parent


def _evidence(pair: dict) -> dict[UUID, ClaimEvidence]:
    claim_id = UUID(pair["claim_id"])
    quote = pair["anchor_quote"]
    # The stored Lane 14 M3a result says whether the quote was contained in the
    # channel; the corpus DB is not available here, so synthesize the same
    # containment outcome for the production anchor layer.
    channel_text = f"{quote} {pair['claim']}" if pair["anchor_contained"] else "anchor quote absent"
    return {
        claim_id: ClaimEvidence(claim_id=claim_id, anchor_quote=quote, channel_text=channel_text)
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="check only the first N pairs")
    parser.add_argument("--costs-path", default=str(EV / "judge_costs.jsonl"))
    args = parser.parse_args()

    load_dotenv()
    data = json.loads((EV / "pairs.json").read_text(encoding="utf-8"))
    pairs = data["pairs"][: args.limit]
    meter = CostMeter(JsonlCostSink(args.costs_path))
    judge = JudgeClient(meter=meter, temperature=0.0, base_delay=0.5, timeout=60.0)

    results: dict[str, dict] = {}
    for index, pair in enumerate(pairs, start=1):
        target = SupportTarget(ref=pair["ref"], claim_id=pair["claim_id"], text=pair["claim"])
        report = check_support(
            [target],
            answer=pair["sentence"],
            evidence=_evidence(pair),
            policy=SupportPolicy.JUDGE,
            judge=judge,
            max_claims=1,
            overlap_threshold=0.0,  # diagnostic: do not gate the judge replay
        )
        verdict = report.verdicts[0]
        results[pair["id"]] = {
            "judge_status": verdict.status.value,
            "judge_reason": verdict.reason,
            "judge_calls": report.judge_calls,
        }
        print(f"[{index}/{len(pairs)}] {pair['id']}: {verdict.status.value}", flush=True)

    payload = {
        "model": JUDGE_MODEL,
        "pairs": len(pairs),
        "results": results,
        "shadow_cost_usd": meter.total_shadow_cost_usd,
        "events": len(meter.events),
    }
    (EV / "judge_results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {len(results)} judge results; shadow ${payload['shadow_cost_usd']:.8f} "
        f"over {payload['events']} metered events",
        flush=True,
    )


if __name__ == "__main__":
    main()
