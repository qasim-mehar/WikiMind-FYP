"""Calibration report for the P2 support check.

Compares the deterministic anchor layer and the qa-entail-v1 judge against the
adjudicated labels on the 48-pair sample, and replays the anchor layer over all
150 stored Lane 14 answers to measure stripping / sufficiency flips. The judge
replay is capped to the sample (metered in judge_costs.jsonl).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

from wikimind.qa.entail import (
    LEXICAL_OVERLAP_THRESHOLD,
    ClaimEvidence,
    SupportPolicy,
    SupportTarget,
    check_support,
    sentences_for_ref,
)

EV = Path(__file__).resolve().parent
L14 = EV.parent / "lane14-evidence"
LABELS = ("SUPPORTED", "UNSUPPORTED", "UNVERIFIABLE")


def _confusion(predictions: list[str], labels: list[str]) -> dict[str, dict[str, int]]:
    matrix = {pred: {label: 0 for label in LABELS} for pred in LABELS}
    for pred, label in zip(predictions, labels):
        matrix[pred][label] += 1
    return matrix


def _binary(predictions: list[str], labels: list[str]) -> dict[str, float | int]:
    """Precision/recall with SUPPORTED as the positive class."""

    tp = sum(1 for p, y in zip(predictions, labels) if p == "SUPPORTED" and y == "SUPPORTED")
    fp = sum(1 for p, y in zip(predictions, labels) if p == "SUPPORTED" and y != "SUPPORTED")
    fn = sum(1 for p, y in zip(predictions, labels) if p != "SUPPORTED" and y == "SUPPORTED")
    not_supported = sum(1 for y in labels if y != "SUPPORTED")
    dangerous = sum(1 for p, y in zip(predictions, labels) if p == "SUPPORTED" and y != "SUPPORTED")
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(tp / (tp + fp), 6) if tp + fp else 1.0,
        "recall": round(tp / (tp + fn), 6) if tp + fn else 1.0,
        "false_negative_rate": round(fn / (fn + tp), 6) if fn + tp else 0.0,
        # The dangerous error: a pair the labels reject, shown as supported.
        "unsupported_marked_supported_rate": (
            round(dangerous / not_supported, 6) if not_supported else 0.0
        ),
    }


def _anchor_prediction(pair: dict) -> str:
    """The production anchor layer, fed the stored Lane 14 M3a containment result.

    The corpus DB is unavailable here, so the channel text is synthesized to
    contain the anchor quote exactly when Lane 14's stored M3a check found it.
    Everything else (normalization, lexical guard, no-content rule) is the real
    ``check_support`` code path.
    """

    claim_id = UUID(pair["claim_id"])
    quote = pair["anchor_quote"]
    channel_text = f"{quote} {pair['claim']}" if pair["anchor_contained"] else "anchor quote absent"
    target = SupportTarget(ref=pair["ref"], claim_id=pair["claim_id"], text=pair["claim"])
    report = check_support(
        [target],
        answer=pair["sentence"],
        evidence={
            claim_id: ClaimEvidence(
                claim_id=claim_id, anchor_quote=quote, channel_text=channel_text
            )
        },
        policy=SupportPolicy.ANCHOR,
    )
    return report.verdicts[0].status.value.upper()


def _all_pairs() -> list[dict]:
    rows = json.loads((L14 / "verification.json").read_text(encoding="utf-8"))
    pairs: list[dict] = []
    for row in rows:
        sufficient = row.get("sufficient")
        sufficient_bool = (
            sufficient if isinstance(sufficient, bool) else str(sufficient).lower() == "true"
        )
        for citation in row.get("cited", []):
            # Same fallback as the production checker: a citation that is not
            # attached to a sentence is judged against the whole answer.
            sentences = sentences_for_ref(row["answer"], citation["ref"]) or [row["answer"]]
            pairs.append(
                {
                    "question_id": row["id"],
                    "sufficient": sufficient_bool,
                    "ref": citation["ref"],
                    "claim_id": citation["claim_id"],
                    "claim": citation["claim"],
                    "anchor_quote": citation["anchor_quote"],
                    "anchor_contained": bool(citation["anchored"]),
                    "sentence": " ".join(sentences),
                }
            )
    return pairs


def _replay_anchor() -> dict[str, float | int]:
    pairs = _all_pairs()
    per_answer: dict[str, list[str]] = defaultdict(list)
    per_answer_sufficient: dict[str, bool] = {}
    rows = json.loads((L14 / "verification.json").read_text(encoding="utf-8"))
    for row in rows:
        sufficient = row.get("sufficient")
        per_answer_sufficient[row["id"]] = (
            sufficient if isinstance(sufficient, bool) else str(sufficient).lower() == "true"
        )
        per_answer[row["id"]]  # every answer counts, including zero-citation ones
    for pair in pairs:
        per_answer[pair["question_id"]].append(_anchor_prediction(pair))
    stripped = sum(1 for pair in pairs if _anchor_prediction(pair) != "SUPPORTED")
    flips = sum(
        1
        for question_id, preds in per_answer.items()
        if per_answer_sufficient.get(question_id) and preds and all(p != "SUPPORTED" for p in preds)
    )
    return {
        "answers": len(per_answer),
        "citation_pairs": len(pairs),
        "citations_stripped": stripped,
        "strip_rate": round(stripped / len(pairs), 6) if pairs else 0.0,
        "answers_flipped_to_insufficient": flips,
        "note": (
            "exact replay of the anchor policy over all stored Lane 14 answers; "
            "anchor_contained is the stored M3a result (corpus DB unavailable here)"
        ),
    }


def main() -> None:
    sample = json.loads((EV / "pairs.json").read_text(encoding="utf-8"))["pairs"]
    adjudicated = json.loads((EV / "adjudicated.json").read_text(encoding="utf-8"))["labels"]
    judge_results = json.loads((EV / "judge_results.json").read_text(encoding="utf-8"))

    ids = [pair["id"] for pair in sample]
    labels = [adjudicated[pair_id]["label"] for pair_id in ids]

    anchor = [_anchor_prediction(pair) for pair in sample]
    judge_raw = [
        judge_results["results"].get(pair_id, {}).get("judge_status", "UNVERIFIABLE").upper()
        for pair_id in ids
    ]
    judge_gated = [
        raw if _anchor_prediction(pair) == "SUPPORTED" else "UNVERIFIABLE"
        for pair, raw in zip(sample, judge_raw)
    ]

    m3b_rows = []
    for pair in sample:
        if pair.get("m3b_entailed") is None:
            continue
        m3b_rows.append(
            {
                "id": pair["id"],
                "m3b_entailed": pair["m3b_entailed"],
                "adjudicated": adjudicated[pair["id"]]["label"],
                "new_judge": judge_raw[ids.index(pair["id"])],
                "anchor": _anchor_prediction(pair),
            }
        )

    anchor_replay = _replay_anchor()
    judged_ids = [
        pair_id
        for pair_id in ids
        if judge_results["results"].get(pair_id, {}).get("judge_status", "").upper()
        in {"SUPPORTED", "UNSUPPORTED"}
    ]
    judged_pred = [judge_raw[ids.index(pair_id)] for pair_id in judged_ids]
    judged_labels = [adjudicated[pair_id]["label"] for pair_id in judged_ids]

    sample_strip_rate = sum(1 for status in judge_gated if status != "SUPPORTED") / len(ids)
    answers_by_question: dict[str, list[str]] = defaultdict(list)
    for pair, status in zip(sample, judge_gated):
        answers_by_question[pair["question_id"]].append(status)
    sample_answers_all_stripped = sum(
        1 for statuses in answers_by_question.values() if all(s != "SUPPORTED" for s in statuses)
    )
    # Projection with an explicit independence caveat: if the sample strip rate
    # applies per citation, an answer with k citations loses all with p^k.
    sufficient_answers = [
        row
        for row in json.loads((L14 / "verification.json").read_text(encoding="utf-8"))
        if str(row.get("sufficient")).lower() == "true"
    ]
    # Project with the rate measured on pairs the judge actually saw; the
    # rate-limited pairs would be UNVERIFIABLE (stripped) in production, so this
    # is the optimistic end of the estimate.
    projected_strip_rate = (
        sum(1 for status in judged_pred if status != "SUPPORTED") / len(judged_pred)
        if judged_pred
        else 0.0
    )
    expected_flips = sum(
        projected_strip_rate ** max(1, len(row.get("cited", []))) for row in sufficient_answers
    )

    payload = {
        "sample_pairs": len(ids),
        "threshold": LEXICAL_OVERLAP_THRESHOLD,
        "label_distribution": dict(Counter(labels)),
        "anchor": {
            "confusion": _confusion(anchor, labels),
            "binary": _binary(anchor, labels),
        },
        "judge_policy_gated": {
            "confusion": _confusion(judge_gated, labels),
            "binary": _binary(judge_gated, labels),
        },
        "judge_diagnostic_ungated": {
            "confusion": _confusion(judge_raw, labels),
            "binary": _binary(judge_raw, labels),
        },
        # The 16 pairs lost to the OpenRouter free-tier daily cap are excluded
        # here so they cannot masquerade as judge errors.
        "judge_available_subset": {
            "pairs": len(judged_ids),
            "excluded_rate_limited": len(ids) - len(judged_ids),
            "confusion": _confusion(judged_pred, judged_labels),
            "binary": _binary(judged_pred, judged_labels),
            "strip_rate": round(
                sum(1 for status in judged_pred if status != "SUPPORTED") / len(judged_ids), 6
            )
            if judged_ids
            else 0.0,
        },
        "anchor_replay": anchor_replay,
        "judge_replay_sample": {
            "pairs": len(ids),
            "citations_stripped": sum(1 for status in judge_gated if status != "SUPPORTED"),
            "strip_rate": round(sample_strip_rate, 6),
            "sample_answers_with_all_sampled_citations_stripped": sample_answers_all_stripped,
            "projection_strip_rate": round(projected_strip_rate, 6),
            "projected_answers_flipped_to_insufficient": round(expected_flips, 3),
            "note": (
                "judge replay is capped to the 48-pair sample; the projection "
                "assumes independent per-citation strip probability and is an "
                "estimate, not a measurement"
            ),
        },
        "m3b_overlap": m3b_rows,
        "judge_shadow_cost_usd": judge_results.get("shadow_cost_usd"),
        "judge_metered_events": judge_results.get("events"),
    }
    (EV / "calibration.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    print("labels:", payload["label_distribution"])
    for name in ("anchor", "judge_policy_gated", "judge_diagnostic_ungated"):
        binary = payload[name]["binary"]
        print(
            f"{name}: precision {binary['precision']:.3f} recall {binary['recall']:.3f} "
            f"FN {binary['fn']} dangerous-rate {binary['unsupported_marked_supported_rate']:.3f}"
        )
    subset = payload["judge_available_subset"]
    print(
        f"judge available subset ({subset['pairs']} pairs, "
        f"{subset['excluded_rate_limited']} rate-limited): "
        f"precision {subset['binary']['precision']:.3f} "
        f"recall {subset['binary']['recall']:.3f} "
        f"dangerous-rate {subset['binary']['unsupported_marked_supported_rate']:.3f}"
    )
    print("anchor replay:", anchor_replay)
    print("judge sample replay:", payload["judge_replay_sample"])


if __name__ == "__main__":
    main()
