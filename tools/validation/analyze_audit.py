"""Analyse a filled blind-audit sheet against its sealed key.

The human fills ``human_verdict`` (PASS / FAIL / INSUFFICIENT) and
``human_notes`` in the CSV produced by ``sample_audit.py``. This script
joins the sheet to the sealed ``key.json`` and reports:

- raw agreement and Cohen's kappa between the human and the agent verdicts
  (binary PASS-vs-FAIL; INSUFFICIENT rows are excluded from kappa and
  listed for adjudication),
- a per-bucket breakdown,
- a disputes list with the human's notes.

Usage::

    python -m tools.validation.analyze_audit \
        --sheet validation-evidence/audit_sheet.filled.csv \
        --key validation-evidence/key.json \
        --out validation-evidence/audit_report.md \
        --json-out validation-evidence/audit_report.json

Stdlib only.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

VALID_VERDICTS = ("PASS", "FAIL", "INSUFFICIENT")


def normalize_verdict(value: str | None) -> str:
    """Upper-case and validate one verdict; blank becomes UNGRADED."""
    if value is None or not str(value).strip():
        return "UNGRADED"
    verdict = str(value).strip().upper()
    if verdict in {"PASS", "PASSED"}:
        return "PASS"
    if verdict in {"FAIL", "FAILED"}:
        return "FAIL"
    if verdict in {"INSUFFICIENT", "INSUFF", "UNCLEAR", "CANNOT-DETERMINE"}:
        return "INSUFFICIENT"
    raise ValueError(f"unknown verdict {value!r}; use PASS, FAIL or INSUFFICIENT")


def cohen_kappa(first: Sequence[str], second: Sequence[str]) -> float | None:
    """Cohen's kappa for two nominal ratings of the same items.

    Returns ``None`` when expected agreement is 1 (kappa undefined).
    """
    if len(first) != len(second):
        raise ValueError("ratings must have the same length")
    n = len(first)
    if n == 0:
        return None
    labels = sorted(set(first) | set(second))
    observed = sum(a == b for a, b in zip(first, second)) / n
    expected = sum((first.count(label) / n) * (second.count(label) / n) for label in labels)
    if abs(1.0 - expected) < 1e-12:
        return None
    return (observed - expected) / (1.0 - expected)


@dataclass
class Row:
    row: str
    bucket: str
    agent_verdict: str
    human_verdict: str = "UNGRADED"
    human_notes: str = ""
    original_id: str = ""
    arm: str = ""


@dataclass
class BucketStats:
    bucket: str
    n: int = 0
    graded: int = 0
    agree: int = 0
    kappa: float | None = None
    disputes: list[str] = field(default_factory=list)


def load_key(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "rows" not in data or not isinstance(data["rows"], list):
        raise ValueError("key.json must contain a 'rows' list")
    return data


def load_sheet(path: str | Path) -> dict[str, tuple[str, str]]:
    """Return row label -> (human verdict, notes)."""
    p = Path(path)
    entries: dict[str, tuple[str, str]] = {}
    if p.suffix.lower() == ".csv":
        # utf-8-sig: Excel's "CSV UTF-8" writes a BOM before the header.
        with p.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            fields = {name.strip().lower() for name in (reader.fieldnames or [])}
            if "row" not in fields:
                raise ValueError("sheet CSV needs a 'row' column")
            for record in reader:
                lowered = {k.strip().lower(): v for k, v in record.items()}
                label = str(lowered.get("row", "")).strip()
                if not label:
                    continue
                if label in entries:
                    raise ValueError(f"duplicate row {label!r} in sheet")
                try:
                    verdict = normalize_verdict(lowered.get("human_verdict"))
                except ValueError as exc:
                    raise ValueError(f"row {label}: {exc}") from exc
                entries[label] = (
                    verdict,
                    (lowered.get("human_notes") or "").strip(),
                )
    else:
        raise ValueError("only CSV sheets are supported")
    return entries


def join_rows(key: dict, sheet: dict[str, tuple[str, str]]) -> list[Row]:
    rows: list[Row] = []
    for entry in key["rows"]:
        label = str(entry["row"])
        human, notes = sheet.get(label, ("UNGRADED", ""))
        agent = normalize_verdict(entry.get("agent_verdict"))
        rows.append(
            Row(
                row=label,
                bucket=str(entry.get("bucket", "unknown")),
                agent_verdict=agent if agent != "UNGRADED" else "UNGRADED",
                human_verdict=human,
                human_notes=notes,
                original_id=str(entry.get("id", "")),
                arm=str(entry.get("arm", "")),
            )
        )
    unknown = sorted(set(sheet) - {r.row for r in rows})
    if unknown:
        raise ValueError(f"sheet rows not present in key: {unknown}")
    return rows


def summarize(rows: Iterable[Row]) -> dict:
    rows = list(rows)
    graded = [r for r in rows if r.human_verdict in {"PASS", "FAIL"}]
    agent_known = [r for r in graded if r.agent_verdict in {"PASS", "FAIL"}]
    agree = sum(r.human_verdict == r.agent_verdict for r in agent_known)
    three_class = [
        r for r in rows if r.human_verdict in VALID_VERDICTS and r.agent_verdict in {"PASS", "FAIL"}
    ]
    per_bucket: dict[str, BucketStats] = {}
    for row in rows:
        stats = per_bucket.setdefault(row.bucket, BucketStats(bucket=row.bucket))
        stats.n += 1
        if row.human_verdict in {"PASS", "FAIL"}:
            stats.graded += 1
            if row.agent_verdict in {"PASS", "FAIL"}:
                if row.human_verdict == row.agent_verdict:
                    stats.agree += 1
                else:
                    stats.disputes.append(row.row)
    for bucket, stats in per_bucket.items():
        subset = [r for r in agent_known if r.bucket == bucket]
        if len(subset) >= 2:  # kappa is degenerate on a single item
            stats.kappa = cohen_kappa(
                [r.human_verdict for r in subset],
                [r.agent_verdict for r in subset],
            )
    disputes = [
        r
        for r in rows
        if (r.human_verdict in {"PASS", "FAIL"} and r.human_verdict != r.agent_verdict)
        or r.human_verdict == "INSUFFICIENT"
    ]
    return {
        "n_rows": len(rows),
        "n_graded_pass_fail": len(agent_known),
        "n_agree": agree,
        "raw_agreement": (agree / len(agent_known)) if agent_known else None,
        "kappa_binary": cohen_kappa(
            [r.human_verdict for r in agent_known],
            [r.agent_verdict for r in agent_known],
        )
        if agent_known
        else None,
        "n_three_class": len(three_class),
        "kappa_three_class": cohen_kappa(
            [r.human_verdict for r in three_class],
            [r.agent_verdict for r in three_class],
        )
        if three_class
        else None,
        "n_insufficient": sum(r.human_verdict == "INSUFFICIENT" for r in rows),
        "n_ungraded": sum(r.human_verdict == "UNGRADED" for r in rows),
        "per_bucket": {
            b: {
                "n": s.n,
                "graded": s.graded,
                "agree": s.agree,
                "kappa": s.kappa,
                "disputes": s.disputes,
            }
            for b, s in sorted(per_bucket.items())
        },
        "disputes": [
            {
                "row": r.row,
                "id": r.original_id,
                "bucket": r.bucket,
                "agent_verdict": r.agent_verdict,
                "human_verdict": r.human_verdict,
                "human_notes": r.human_notes,
            }
            for r in disputes
        ],
    }


def render_markdown(summary: dict, *, sheet: str = "", key: str = "") -> str:
    def fmt(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.3f}"

    lines = [
        "# Blind audit analysis",
        "",
        f"Sheet: `{sheet}` · Key: `{key}`",
        "",
        f"- Rows in sample: **{summary['n_rows']}**",
        f"- PASS/FAIL rows compared: **{summary['n_graded_pass_fail']}**",
        (
            f"- Agreement: **{summary['n_agree']}/{summary['n_graded_pass_fail']}** "
            f"(raw **{fmt(summary['raw_agreement'])}**)"
        ),
        f"- Cohen's kappa (binary PASS/FAIL): **{fmt(summary['kappa_binary'])}**",
        (
            f"- Cohen's kappa (3-class, INSUFFICIENT included): "
            f"**{fmt(summary['kappa_three_class'])}** over {summary['n_three_class']} rows"
        ),
        f"- INSUFFICIENT rows needing adjudication: **{summary['n_insufficient']}**",
        f"- Ungraded rows: **{summary['n_ungraded']}**",
        "",
        "## Per bucket",
        "",
        "| Bucket | n | Graded | Agree | Kappa |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for bucket, stats in summary["per_bucket"].items():
        lines.append(
            f"| {bucket} | {stats['n']} | {stats['graded']} | "
            f"{stats['agree']} | {fmt(stats['kappa'])} |"
        )
    lines += ["", "## Disputes (human ≠ agent, or human INSUFFICIENT)", ""]
    if not summary["disputes"]:
        lines.append("None.")
    else:
        lines += [
            "| Row | ID | Bucket | Agent | Human | Human notes |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for d in summary["disputes"]:
            notes = d["human_notes"].replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {d['row']} | {d['id']} | {d['bucket']} | {d['agent_verdict']} | "
                f"{d['human_verdict']} | {notes} |"
            )
    lines += [
        "",
        "## How to read this",
        "",
        "- Kappa: < 0 poor, 0–0.20 slight, 0.21–0.40 fair, 0.41–0.60 moderate,",
        "  0.61–0.80 substantial, 0.81–1.00 almost perfect (Landis & Koch).",
        "- A dispute is not automatically an agent error: read the notes, then",
        "  adjudicate with a second rater if the disagreement is substantive.",
        "- INSUFFICIENT rows are excluded from the binary kappa; they are",
        "  included in the 3-class kappa and are not a PASS or FAIL.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sheet", required=True, help="filled CSV sheet")
    parser.add_argument("--key", required=True, help="sealed key.json")
    parser.add_argument("--out", help="Markdown report path")
    parser.add_argument("--json-out", help="JSON report path")
    args = parser.parse_args(argv)

    try:
        key = load_key(args.key)
        sheet = load_sheet(args.sheet)
        summary = summarize(join_rows(key, sheet))
        markdown = render_markdown(summary, sheet=args.sheet, key=args.key)
    except (ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.out:
        Path(args.out).write_text(markdown, encoding="utf-8", newline="\n")
    else:
        print(markdown)
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
