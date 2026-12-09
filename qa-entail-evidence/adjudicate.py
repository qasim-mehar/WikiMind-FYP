"""Merge the two independent label sets, measure agreement, and adjudicate.

Agreements stand as-is. Disagreements are adjudicated against
`label_rubric.md` by the lane author and recorded in `adjudications.json`
(one entry per disagreement: chosen label + reason). This script never invents
an adjudication: a disagreement without a recorded adjudication is an error.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

EV = Path(__file__).resolve().parent
LABELS = ("SUPPORTED", "UNSUPPORTED", "UNVERIFIABLE")


def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters over categorical labels."""

    if len(a) != len(b) or not a:
        return 0.0
    observed = sum(1 for x, y in zip(a, b) if x == y) / len(a)
    expected = sum(
        (sum(1 for x in a if x == label) / len(a)) * (sum(1 for y in b if y == label) / len(b))
        for label in LABELS
    )
    if expected >= 1.0:
        return 1.0
    return (observed - expected) / (1.0 - expected)


def main() -> None:
    pairs = json.loads((EV / "pairs.json").read_text(encoding="utf-8"))["pairs"]
    labels_a = json.loads((EV / "labels_a.json").read_text(encoding="utf-8"))
    labels_b = json.loads((EV / "labels_b.json").read_text(encoding="utf-8"))
    adjudications_path = EV / "adjudications.json"
    adjudications = (
        json.loads(adjudications_path.read_text(encoding="utf-8"))
        if adjudications_path.exists()
        else {}
    )

    ids = [pair["id"] for pair in pairs]
    missing = [
        (name, pair_id)
        for name, labels in (("A", labels_a), ("B", labels_b))
        for pair_id in ids
        if pair_id not in labels or labels[pair_id].get("label") not in LABELS
    ]
    if missing:
        raise SystemExit(f"missing/invalid labels: {missing[:5]}")

    a = [labels_a[pair_id]["label"] for pair_id in ids]
    b = [labels_b[pair_id]["label"] for pair_id in ids]
    agreement = sum(1 for x, y in zip(a, b) if x == y) / len(ids)
    kappa = cohen_kappa(a, b)
    disagreements = [
        pair_id for pair_id in ids if labels_a[pair_id]["label"] != labels_b[pair_id]["label"]
    ]

    unresolved = [pair_id for pair_id in disagreements if pair_id not in adjudications]
    if unresolved:
        print(f"{len(unresolved)} disagreements need adjudication in adjudications.json:")
        for pair_id in unresolved:
            print(f"  {pair_id}: A={labels_a[pair_id]['label']} B={labels_b[pair_id]['label']}")
            print(f"    A reason: {labels_a[pair_id].get('reason', '')}")
            print(f"    B reason: {labels_b[pair_id].get('reason', '')}")
        raise SystemExit(1)

    merged: dict[str, dict] = {}
    for pair_id in ids:
        if pair_id in disagreements:
            choice = adjudications[pair_id]
            merged[pair_id] = {
                "label": choice["label"],
                "source": "adjudicated",
                "reason": choice.get("reason", ""),
                "label_a": labels_a[pair_id]["label"],
                "label_b": labels_b[pair_id]["label"],
            }
        else:
            merged[pair_id] = {
                "label": a[ids.index(pair_id)],
                "source": "agreement",
                "reason": labels_a[pair_id].get("reason", ""),
                "label_a": labels_a[pair_id]["label"],
                "label_b": labels_b[pair_id]["label"],
            }

    payload = {
        "pairs": len(ids),
        "raw_agreement": round(agreement, 6),
        "cohen_kappa": round(kappa, 6),
        "disagreements": len(disagreements),
        "disagreement_pairs": disagreements,
        "label_distribution_a": dict(Counter(a)),
        "label_distribution_b": dict(Counter(b)),
        "label_distribution_adjudicated": dict(Counter(v["label"] for v in merged.values())),
        "labels": merged,
    }
    (EV / "adjudicated.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(
        f"agreement {agreement:.3f} kappa {kappa:.3f} disagreements {len(disagreements)} "
        f"of {len(ids)}"
    )


if __name__ == "__main__":
    main()
