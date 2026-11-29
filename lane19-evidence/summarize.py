"""Compute the Lane 19 before/after summary from the ledger and probe results."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EV = ROOT / "lane19-evidence"


def load_jsonl(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def main() -> None:
    probes = json.loads((EV / "probes.json").read_text(encoding="utf-8"))["probes"]
    print("probes_sha256=" + hashlib.sha256((EV / "probes.json").read_bytes()).hexdigest())
    print(f"probe_count={len(probes)}")

    events = load_jsonl(ROOT / "lane19-costs.jsonl")
    total = sum(float(event.get("shadow_cost_usd", 0)) for event in events)
    print(f"ledger_events={len(events)} shadow_usd={total:.12f}")
    print(f"call_sites={dict(Counter(str(event.get('call_site')) for event in events))}")
    runaway = [event for event in events if int(event.get("out_tokens", 0) or 0) > 10_000]
    print(f"runaway_events={len(runaway)}")

    arms: dict[str, dict[str, object]] = {}
    for arm in ("baseline", "post"):
        rows = load_jsonl(EV / f"probe-{arm}.jsonl")
        if not rows:
            print(f"{arm}: NOT AVAILABLE")
            continue
        verdicts = Counter(str(row["verdict"]) for row in rows)
        by_category: dict[str, Counter[str]] = {}
        for row in rows:
            by_category.setdefault(str(row["category"]), Counter())[str(row["verdict"])] += 1
        events_used = sum(int(row.get("ledger_events", 0) or 0) for row in rows)
        print(
            f"{arm}: n={len(rows)} PASS={verdicts['PASS']} FAIL={verdicts['FAIL']} "
            f"ERROR={verdicts['ERROR']} accuracy={verdicts['PASS'] / len(rows):.3f} "
            f"ledger_events={events_used}"
        )
        for category in sorted(by_category):
            counter = by_category[category]
            print(
                f"  {category:<11} PASS={counter['PASS']} FAIL={counter['FAIL']} "
                f"ERROR={counter['ERROR']}"
            )
        arms[arm] = {str(row["id"]): row for row in rows}

    if "baseline" in arms and "post" in arms:
        print("\nper-probe:")
        for probe in probes:
            pid = str(probe["id"])
            base = arms["baseline"].get(pid, {})
            post = arms["post"].get(pid, {})
            print(
                f"  {pid} {probe['category']:<11} baseline={base.get('verdict', '-'):<5} "
                f"post={post.get('verdict', '-'):<5} "
                f"post_events={post.get('ledger_events', '-')}"
            )


if __name__ == "__main__":
    main()
