"""Build the stratified (sentence, claim) calibration sample from Lane 14 evidence.

Reads the stored `lane14-evidence/verification.json` (never re-runs the corpus)
and writes `pairs.json` with one record per sampled pair. Selection is
deterministic: buckets get a fixed allocation, and inside each bucket the
sample is balanced between pairs whose lexical overlap is below / at or above
the production guard threshold, picked evenly across the sorted candidate list.
"""

from __future__ import annotations

import json
from pathlib import Path

from wikimind.qa.entail import (
    LEXICAL_OVERLAP_THRESHOLD,
    sentence_overlap,
    sentences_for_ref,
)

EV = Path(__file__).resolve().parent
L14 = EV.parent / "lane14-evidence"

# Fixed allocation, 48 pairs total (the task floor is 40). Bucket names match
# lane14-evidence/questions.json.
ALLOCATION = {
    "single-hop": 12,
    "multi-hop": 12,
    "contradiction": 10,
    "aggregation": 8,
    "unanswerable": 6,
}
SEED_NOTE = "deterministic even-spacing selection; no RNG"


def _evenly_spaced(items: list[dict], count: int) -> list[dict]:
    """Pick ``count`` items spread evenly across a sorted list."""

    if count >= len(items):
        return list(items)
    if count <= 0:
        return []
    step = len(items) / count
    return [items[int(index * step)] for index in range(count)]


def _m3b_index() -> dict[tuple[str, str], bool]:
    path = L14 / "m3b_judgments.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        (str(item["question"]), str(item["ref"]).lower()): bool(item["entailed"])
        for item in data.get("details", [])
    }


def _candidates() -> list[dict]:
    rows = json.loads((L14 / "verification.json").read_text(encoding="utf-8"))
    m3b = _m3b_index()
    candidates: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        for citation in row.get("cited", []):
            sentences = sentences_for_ref(row["answer"], citation["ref"])
            for sentence in sentences:
                key = (row["id"], citation["ref"], sentence)
                if key in seen:
                    continue
                seen.add(key)
                overlap = sentence_overlap(sentence, citation["claim"])
                candidates.append(
                    {
                        "id": f"{row['id']}:{citation['ref']}:{len(seen)}",
                        "question_id": row["id"],
                        "bucket": row["bucket"],
                        "ref": citation["ref"],
                        "claim_id": citation["claim_id"],
                        "document_slug": citation["slug"],
                        "sentence": sentence,
                        "claim": citation["claim"],
                        "anchor_quote": citation["anchor_quote"],
                        "anchor_contained": bool(citation["anchored"]),
                        "lexical_overlap": round(overlap, 6),
                        "lexical_guard_pass": overlap >= LEXICAL_OVERLAP_THRESHOLD,
                        "m3b_entailed": m3b.get((row["id"], citation["ref"].lower())),
                    }
                )
    return candidates


def main() -> None:
    candidates = _candidates()
    sampled: list[dict] = []
    for bucket, count in ALLOCATION.items():
        pool = sorted(
            (item for item in candidates if item["bucket"] == bucket),
            key=lambda item: (item["question_id"], item["ref"], item["sentence"]),
        )
        low = [item for item in pool if not item["lexical_guard_pass"]]
        high = [item for item in pool if item["lexical_guard_pass"]]
        low_count = min(len(low), count // 2)
        sampled.extend(_evenly_spaced(low, low_count))
        sampled.extend(_evenly_spaced(high, count - low_count))

    payload = {
        "source": "lane14-evidence/verification.json",
        "corpus_db": "not available in this environment; anchor_contained is the stored Lane 14 M3a result",
        "selection": {"allocation": ALLOCATION, "method": SEED_NOTE},
        "threshold": LEXICAL_OVERLAP_THRESHOLD,
        "candidates": len(candidates),
        "pairs": sorted(sampled, key=lambda item: item["id"]),
    }
    (EV / "pairs.json").write_text(
        json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(sampled)} pairs from {len(candidates)} candidates -> {EV / 'pairs.json'}")


if __name__ == "__main__":
    main()
