"""Build a blinded, stratified audit sheet from stored answers.

The human auditor sees only the question, the answer, and the cited
evidence, in a seeded shuffled order. Arm/system identity, agent verdicts,
draft verdicts and override history stay in a sealed ``key.json``.

Two input modes:

1. Generic JSONL (one record per answer)::

       {"id": "Q01", "bucket": "single-hop", "question": "...",
        "answer": "...", "cited_evidence": ["..."], "arm": "compile",
        "agent_verdict": "PASS", "override": null, "expected": "answer-present"}

   Only ``question``, ``answer`` and ``cited_evidence`` ever reach the
   sheet. ``--answer-key`` is optional; if given, it may be a list, a dict
   with ``answer_key``/``questions``, or an id -> record mapping, and fills
   in question/bucket/expected when the answers file omits them.

2. Lane 14 evidence directory::

       python -m tools.validation.sample_audit --lane14 lane14-evidence ...

   The adapter reads ``questions.json``, ``answer_key.json``,
   ``answers/<QID>.txt`` (final answers only, never attempts or
   ``answers/window1``), ``verdicts.json`` and ``verdict_overrides.json``.
   Header fields ``retrieval``, ``shadow``, ``wall``, ``sufficient`` and the
   loader noise are dropped; ``question``, ``answer`` and the citation
   block are kept.

Outputs in ``--out``: ``audit_sheet.md``, ``audit_sheet.csv`` (with empty
``human_verdict``/``human_notes`` columns) and ``key.json``.

Sampling: N is split across buckets proportionally with the largest
remainder, at least one per non-empty bucket when N allows; within a bucket
records are ranked by a SHA-256 of (seed, id, arm) and the sheet order is a
second seeded hash. Deterministic across Python versions; the same seed and
inputs give byte-identical files.

Usage::

    python -m tools.validation.sample_audit \
        --lane14 lane14-evidence --n 30 --seed 20261208 --out /tmp/audit

Stdlib only.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

SAFE_FIELDS = ("question", "answer", "cited_evidence")
SHEET_COLUMNS = ("row", "question", "answer", "cited_evidence", "human_verdict", "human_notes")
DEFAULT_N = 30
DEFAULT_SEED = 20261208

# Tokens that would hint at the arm, the agent verdict, or the run internals.
LEAK_PATTERNS = {
    "product": re.compile(r"\b(wikimind|compendium)\b", re.IGNORECASE),
    "arm": re.compile(r"\barm\s*[ab]\b|\bbaseline\s+arm\b|\brag\s+baseline\b", re.IGNORECASE),
    "verdict": re.compile(r"\b(verdict|overrid\w*|graded?\s+(pass|fail))\b", re.IGNORECASE),
    "run_internals": re.compile(
        r"\b(retrieval|shadow|wall time|entailment rate)\s*:", re.IGNORECASE
    ),
    "bucket": re.compile(r"\b(single-hop|multi-hop|aggregation|unanswerable)\b", re.IGNORECASE),
}


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------
@dataclass
class AnswerRecord:
    id: str
    bucket: str
    question: str
    answer: str
    cited_evidence: str = ""
    arm: str = "unknown"
    meta: dict | None = None

    def key_entry(self, row: str) -> dict:
        entry = dict(self.meta or {})
        # Reserved fields win over arbitrary input metadata.
        entry.update(
            {
                "row": row,
                "id": self.id,
                "bucket": self.bucket,
                "arm": self.arm,
                "answer_sha256": hashlib.sha256(self.answer.encode("utf-8")).hexdigest(),
            }
        )
        return entry


def _stable_hash(*parts: object) -> str:
    payload = "\x1f".join(str(p) for p in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _normalize_cited(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return "\n".join(str(v).strip() for v in value if str(v).strip())
    return str(value).strip()


def _record_from_mapping(raw: dict, *, origin: str = "") -> AnswerRecord:
    qid = str(raw.get("id", raw.get("question_id", ""))).strip()
    if not qid:
        raise ValueError(f"record without id ({origin})")
    question = str(raw.get("question", "")).strip()
    answer = str(raw.get("answer", "")).strip()
    cited = _normalize_cited(raw.get("cited_evidence"))
    if not cited:
        cited = extract_cited_evidence(answer)
    meta = {
        k: v for k, v in raw.items() if k not in SAFE_FIELDS and k not in {"id", "bucket", "arm"}
    }
    return AnswerRecord(
        id=qid,
        bucket=str(raw.get("bucket", "unspecified")).strip() or "unspecified",
        question=question,
        answer=answer,
        cited_evidence=cited,
        arm=str(raw.get("arm", "unknown")).strip() or "unknown",
        meta=meta,
    )


def load_answers_jsonl(path: str | Path) -> list[AnswerRecord]:
    records = []
    for lineno, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if line:
            try:
                records.append(_record_from_mapping(json.loads(line), origin=f"{path}:{lineno}"))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: bad JSON: {exc}") from exc
    if not records:
        raise ValueError(f"no answer records in {path}")
    return records


def validate_records(records: Sequence[AnswerRecord]) -> None:
    """Every record needs a question; the answer key may supply it."""
    missing = [r.id for r in records if not r.question]
    if missing:
        raise ValueError(f"records without a question (and no answer key entry): {missing}")


def load_answer_key(path: str | Path) -> dict[str, dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for field in ("answer_key", "questions", "items"):
            if field in data and isinstance(data[field], list):
                data = data[field]
                break
        else:
            # id -> record mapping
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    if not isinstance(data, list):
        raise TypeError("answer key must be a list or an id -> record mapping")
    return {str(item.get("id", item.get("question_id"))): item for item in data}


def merge_answer_key(records: Iterable[AnswerRecord], key: dict[str, dict]) -> list[AnswerRecord]:
    merged = []
    for record in records:
        entry = key.get(record.id, {})
        question = record.question or str(entry.get("question", "")).strip()
        bucket = (
            record.bucket
            if record.bucket != "unspecified"
            else str(entry.get("bucket", "unspecified"))
        )
        meta = dict(record.meta or {})
        for field in ("expected", "rubric", "target", "status"):
            if field in entry and field not in meta:
                meta[field] = entry[field]
        merged.append(
            AnswerRecord(
                id=record.id,
                bucket=bucket,
                question=question,
                answer=record.answer,
                cited_evidence=record.cited_evidence or extract_cited_evidence(record.answer),
                arm=record.arm,
                meta=meta,
            )
        )
    return merged


# ---------------------------------------------------------------------------
# Lane 14 adapter
# ---------------------------------------------------------------------------
ANSWER_HEADERS = ("question", "answer", "sufficient", "citations", "retrieval", "shadow", "wall")


def parse_answer_file(text: str) -> dict[str, str]:
    """Split a Lane 14 answer file into its header sections.

    Everything before ``question:`` (loader noise) and after ``wall:`` is
    discarded. ``citations`` collects the indented citation lines.
    """
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        match = re.match(r"^(" + "|".join(ANSWER_HEADERS) + r"):\s?(.*)$", line)
        if match:
            current = match.group(1)
            sections[current] = [match.group(2)]
        elif (
            current == "citations"
            and line.strip()
            or current in {"answer", "question"}
            and line.strip()
        ):
            sections[current].append(line.strip())
    return {name: "\n".join(parts).strip() for name, parts in sections.items()}


def extract_cited_evidence(answer: str) -> str:
    """Pull bracketed citation refs out of prose when no citation block exists."""
    refs = re.findall(r"\[(c-[0-9a-f]{6,})\]", answer)
    seen: list[str] = []
    for ref in refs:
        if ref not in seen:
            seen.append(ref)
    return "\n".join(seen)


def load_lane14(directory: str | Path) -> list[AnswerRecord]:
    root = Path(directory)
    questions = {
        q["id"]: q
        for q in json.loads((root / "questions.json").read_text(encoding="utf-8"))["questions"]
    }
    key_entries = json.loads((root / "answer_key.json").read_text(encoding="utf-8"))["answer_key"]
    key = {entry["id"]: entry for entry in key_entries}
    verdicts = {
        v["id"]: v for v in json.loads((root / "verdicts.json").read_text(encoding="utf-8"))
    }
    overrides_path = root / "verdict_overrides.json"
    overrides = (
        json.loads(overrides_path.read_text(encoding="utf-8")) if overrides_path.exists() else {}
    )
    records: list[AnswerRecord] = []
    skipped: list[str] = []
    for qid in sorted(questions):
        path = root / "answers" / f"{qid}.txt"
        if not path.exists():
            skipped.append(f"{qid}: no final answer file")
            continue
        sections = parse_answer_file(path.read_text(encoding="utf-8"))
        answer = sections.get("answer", "")
        if not answer or answer.startswith("error:"):
            skipped.append(f"{qid}: empty or failed answer")
            continue
        verdict = verdicts.get(qid, {})
        key_entry = key.get(qid, {})
        records.append(
            AnswerRecord(
                id=qid,
                bucket=questions[qid]["bucket"],
                question=sections.get("question") or questions[qid]["question"],
                answer=answer,
                cited_evidence=sections.get("citations", ""),
                arm="compile",
                meta={
                    "agent_verdict": verdict.get("verdict"),
                    "draft_verdict": verdict.get("draft"),
                    "override": overrides.get(qid),
                    "expected": key_entry.get("expected"),
                    "status": key_entry.get("status"),
                    "sufficient": verdict.get("sufficient"),
                    "source_file": str(path),
                },
            )
        )
    if skipped:
        print(f"[sample_audit] skipped {len(skipped)} lane14 answers: {'; '.join(skipped)}")
    return records


# ---------------------------------------------------------------------------
# Sampling and blinding
# ---------------------------------------------------------------------------
def allocate(bucket_sizes: dict[str, int], n: int) -> dict[str, int]:
    """Proportional allocation with largest remainder.

    When ``n`` is smaller than the number of non-empty buckets, whole
    buckets are taken by size instead (one bucket per row); with larger
    ``n`` allocation is proportional, so a very small bucket can receive 0.
    """
    total = sum(bucket_sizes.values())
    if n >= total:
        return dict(bucket_sizes)
    if n < len(bucket_sizes):
        # Not enough rows for one per bucket: take whole buckets by size.
        ranked = sorted(bucket_sizes, key=lambda b: (-bucket_sizes[b], b))
        return {b: (1 if i < n else 0) for i, b in enumerate(ranked)}
    quotas = {b: n * size / total for b, size in bucket_sizes.items()}
    alloc = {b: min(math.floor(q), bucket_sizes[b]) for b, q in quotas.items()}
    remaining = n - sum(alloc.values())
    ranked = sorted(
        bucket_sizes,
        key=lambda b: (-(quotas[b] - math.floor(quotas[b])), b),
    )
    while remaining > 0:
        progressed = False
        for bucket in ranked:
            if remaining == 0:
                break
            if alloc[bucket] < bucket_sizes[bucket]:
                alloc[bucket] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    # Redistribute if a bucket was capped below its allocation.
    shortfall = n - sum(alloc.values())
    for bucket in sorted(bucket_sizes, key=lambda b: (-bucket_sizes[b], b)):
        while shortfall > 0 and alloc[bucket] < bucket_sizes[bucket]:
            alloc[bucket] += 1
            shortfall -= 1
    return alloc


def sample(
    records: Sequence[AnswerRecord], n: int = DEFAULT_N, seed: int = DEFAULT_SEED
) -> list[AnswerRecord]:
    if n <= 0:
        raise ValueError("n must be positive")
    if not records:
        raise ValueError("no records to sample")
    by_bucket: dict[str, list[AnswerRecord]] = {}
    for record in records:
        by_bucket.setdefault(record.bucket, []).append(record)
    allocation = allocate({b: len(rs) for b, rs in by_bucket.items()}, n)
    selected: list[AnswerRecord] = []
    for bucket in sorted(by_bucket):
        ranked = sorted(
            by_bucket[bucket],
            key=lambda r: (_stable_hash(seed, bucket, r.id, r.arm), r.id),
        )
        selected.extend(ranked[: allocation[bucket]])
    selected.sort(key=lambda r: (_stable_hash(seed, "sheet", r.id, r.arm), r.id))
    return selected


def row_labels(count: int) -> list[str]:
    width = max(2, len(str(count)))
    return [f"A{i:0{width}d}" for i in range(1, count + 1)]


def leak_scan(records: Sequence[AnswerRecord]) -> dict[str, list[str]]:
    findings: dict[str, list[str]] = {}
    for record in records:
        for field in SAFE_FIELDS:
            value = getattr(record, field)
            if record.id and re.search(
                rf"(?<![A-Za-z0-9]){re.escape(record.id)}(?![A-Za-z0-9])", value
            ):
                findings.setdefault(f"{field}:id", []).append(f"{record.id}: {record.id!r}")
            for name, pattern in LEAK_PATTERNS.items():
                match = pattern.search(value)
                if match:
                    findings.setdefault(f"{field}:{name}", []).append(
                        f"{record.id}: {match.group(0)!r}"
                    )
    return findings


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def render_markdown(records: Sequence[AnswerRecord]) -> str:
    labels = row_labels(len(records))
    lines = [
        "# Blind audit sheet",
        "",
        (
            "Grade each row with the Ruling 25 rubric "
            "(`docs/validation/audit-rubric.md`). Do not open `key.json`."
        ),
        "",
        "Verdicts: **PASS** / **FAIL** / **INSUFFICIENT**, plus a one-line note.",
        "",
    ]
    for label, record in zip(labels, records):
        lines += [
            f"## Row {label}",
            "",
            f"**Question:** {record.question}",
            "",
            "**Answer:**",
            "",
            record.answer,
            "",
        ]
        if record.cited_evidence:
            lines += ["**Cited evidence:**", "", record.cited_evidence, ""]
        lines += [f"**Human verdict ({label}):** ______", "", "**Notes:**", "", "---", ""]
    return "\n".join(lines)


def write_outputs(
    records: Sequence[AnswerRecord],
    out_dir: str | Path,
    *,
    seed: int,
    n_requested: int,
    key_path: str | Path | None = None,
) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    labels = row_labels(len(records))
    sheet_md = out / "audit_sheet.md"
    sheet_csv = out / "audit_sheet.csv"
    key_path = Path(key_path) if key_path else out / "key.json"
    if key_path.resolve() in {sheet_md.resolve(), sheet_csv.resolve()}:
        raise ValueError(f"--key-out collides with an audit sheet path: {key_path}")
    key_path.parent.mkdir(parents=True, exist_ok=True)

    sheet_md.write_text(render_markdown(records), encoding="utf-8", newline="\n")
    with sheet_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for label, record in zip(labels, records):
            writer.writerow(
                {
                    "row": label,
                    "question": record.question,
                    "answer": record.answer,
                    "cited_evidence": record.cited_evidence,
                    "human_verdict": "",
                    "human_notes": "",
                }
            )
    key = {
        "seed": seed,
        "n_requested": n_requested,
        "n_sampled": len(records),
        "buckets": {
            bucket: sum(r.bucket == bucket for r in records)
            for bucket in sorted({r.bucket for r in records})
        },
        "sheet_columns": list(SHEET_COLUMNS),
        "rows": [record.key_entry(label) for label, record in zip(labels, records)],
    }
    key_path.write_text(
        json.dumps(key, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    try:
        key_path.chmod(0o600)
    except OSError:  # pragma: no cover - non-POSIX filesystems
        pass
    return {"sheet_md": sheet_md, "sheet_csv": sheet_csv, "key": key_path}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--answers", help="answers JSONL")
    source.add_argument("--lane14", help="Lane 14 evidence directory")
    parser.add_argument("--answer-key", help="optional answer key (generic mode)")

    def positive_int(text: str) -> int:
        value = int(text)
        if value <= 0:
            raise argparse.ArgumentTypeError("must be positive")
        return value

    parser.add_argument(
        "--n", type=positive_int, default=DEFAULT_N, help="sample size (default 30)"
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument(
        "--key-out",
        help="sealed key path, ideally outside the sheet directory (default: <out>/key.json)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 2 if the leak scan finds anything (artifacts are still written for inspection)",
    )
    args = parser.parse_args(argv)

    try:
        if args.lane14:
            records = load_lane14(args.lane14)
        else:
            records = load_answers_jsonl(args.answers)
            if args.answer_key:
                records = merge_answer_key(records, load_answer_key(args.answer_key))
        validate_records(records)
        chosen = sample(records, args.n, args.seed)
        leaks = leak_scan(chosen)
        paths = write_outputs(
            chosen, args.out, seed=args.seed, n_requested=args.n, key_path=args.key_out
        )
    except (ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"sampled {len(chosen)}/{len(records)} answers across "
        f"{len({r.bucket for r in chosen})} buckets"
    )
    for bucket in sorted({r.bucket for r in chosen}):
        print(f"  {bucket}: {sum(r.bucket == bucket for r in chosen)}")
    if leaks:
        print("WARNING: possible de-blinding cues in sheet fields:")
        for where, hits in sorted(leaks.items()):
            print(f"  {where}: {len(hits)} hit(s), e.g. {hits[0]}")
    else:
        print("leak scan: no arm/verdict/product tokens in sheet fields")
    for name, path in paths.items():
        print(f"wrote {name}: {path}")
    if leaks and args.strict:
        print("strict mode: refusing a sheet with possible de-blinding cues")
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
