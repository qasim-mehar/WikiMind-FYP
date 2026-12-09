"""Paired power check for the V0 evaluation.

The V0 decision statistic is the lower bound ``L`` of a 95% confidence
interval on the paired accuracy difference (Compendium minus strong-RAG
baseline) over questions (V0_PROTOCOL.md, "Metrics and decision rule").
This module estimates, from a small paired pilot, how wide that interval
will be and how many paired questions a full run needs for a target
half-width (8 or 10 percentage points).

Input (JSONL or CSV), one record per paired question::

    {"id": "Q01", "baseline": 0, "compile": 1}
    {"id": "Q02", "baseline_correct": 0.5, "compile_correct": 0.5}
    {"id": "Q03", "d": 0.0}

``baseline``/``compile`` are per-question accuracies, usually averaged over
the protocol's three runs; ``d = compile - baseline`` may be supplied
directly. Values live in [-1, 1] (1 = Compendum right and baseline wrong,
-1 = the reverse, 0 = tie).

Formula (documented in docs/validation/power-check.md)::

    d_bar = mean(d_i)
    s     = sample standard deviation of d_i (ddof=1)
    half_width(n) = t_{0.975, n-1} * s / sqrt(n)
    n_required(target) = smallest n with half_width(n) <= target

Assumptions: questions are independent; the pilot is representative of the
full question set (same mix of buckets); one paired difference per question;
the normal/t approximation is adequate for the paired mean; the target is a
two-sided 95% half-width. The pilot standard deviation is itself uncertain,
which is why the doc recommends rounding up and re-checking after the first
batch of the full run.

Usage::

    python -m tools.validation.power_check --input pilot.jsonl
    python -m tools.validation.power_check --input pilot.csv --targets 8 10

No third-party dependencies, no network.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TARGETS = (8.0, 10.0)  # percentage points, per V0_PROTOCOL.md
Z_975 = 1.959963984540054


# ---------------------------------------------------------------------------
# Student-t quantile (stdlib only)
# ---------------------------------------------------------------------------
def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 200):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: int) -> float:
    """CDF of Student's t distribution."""
    if df <= 0:
        raise ValueError("df must be positive")
    if t == 0:
        return 0.5
    x = df / (df + t * t)
    tail = 0.5 * _betai(df / 2.0, 0.5, x)
    return 1.0 - tail if t > 0 else tail


def t_ppf(p: float, df: int) -> float:
    """Quantile of Student's t via bisection on the CDF (p in (0, 1))."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0, 1)")
    if p == 0.5:
        return 0.0
    if p < 0.5:
        return -t_ppf(1.0 - p, df)
    lo, hi = 0.0, 1000.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


# ---------------------------------------------------------------------------
# Pilot data
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PairedRecord:
    id: str
    baseline: float
    compile: float

    @property
    def d(self) -> float:
        return self.compile - self.baseline


def _as_float(value: object) -> float:
    if not isinstance(value, (int, float, str)):
        raise TypeError(f"cannot read {value!r} as a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{value!r} is not a finite number")
    return number


def _accuracy(value: object, name: str) -> float:
    number = _as_float(value)
    if not 0.0 <= number <= 1.0:
        raise ValueError(f"{name}={value!r} must be a per-question accuracy in [0, 1]")
    return number


def _difference(value: object, name: str) -> float:
    number = _as_float(value)
    if not -1.0 <= number <= 1.0:
        raise ValueError(f"{name}={value!r} must be a paired difference in [-1, 1]")
    return number


def _record_from_mapping(row: dict) -> PairedRecord:
    qid = str(row.get("id", row.get("question_id", ""))).strip()
    if not qid:
        raise ValueError("paired record is missing an id")
    if "d" in row and row["d"] not in (None, ""):
        d = _difference(row["d"], f"{qid}.d")
        return PairedRecord(qid, 0.0, d)
    base = row.get("baseline", row.get("baseline_correct"))
    comp = row.get("compile", row.get("compile_correct"))
    if base is None or comp is None:
        raise ValueError(f"record {qid!r} needs baseline+compile or d")
    return PairedRecord(qid, _accuracy(base, f"{qid}.baseline"), _accuracy(comp, f"{qid}.compile"))


def load_paired(path: str | Path) -> list[PairedRecord]:
    """Load paired pilot records from JSONL or CSV."""
    p = Path(path)
    rows: list[dict] = []
    if p.suffix.lower() in {".jsonl", ".ndjson"}:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    elif p.suffix.lower() == ".csv":
        with p.open(newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
    elif p.suffix.lower() == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("records", data.get("pairs", data.get("items", [])))
        rows = list(data)
    else:
        raise ValueError(f"unsupported input extension: {p.suffix}")
    records = [_record_from_mapping(r) for r in rows]
    ids = [r.id for r in records]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate question ids in paired data")
    if not records:
        raise ValueError("no paired records found")
    return records


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PowerSummary:
    n: int
    mean_d: float
    sd_d: float
    ci_low: float
    ci_high: float
    half_width: float
    required_n: dict[float, int]


def ci_half_width(sd: float, n: int) -> float:
    """95% two-sided half-width of the mean with a t critical value."""
    if n < 2:
        raise ValueError("need at least 2 paired questions")
    return t_ppf(0.975, n - 1) * sd / math.sqrt(n)


def required_n(sd: float, target: float, *, max_n: int = 1_000_000) -> int:
    """Smallest n whose t-based 95% half-width is at most ``target``.

    ``target`` is in the same units as ``sd`` (e.g. 0.08 for 8 points).
    Returns ``max_n`` if the target cannot be met (e.g. sd == 0 is trivial:
    returns 2).
    """
    if target <= 0:
        raise ValueError("target must be positive")
    if sd == 0:
        return 2
    # Start from the normal approximation, grow until the t-based width fits,
    # then binary-search down to the smallest n that still fits.
    hi = max(2, math.ceil((Z_975 * sd / target) ** 2))
    while hi < max_n and ci_half_width(sd, hi) > target:
        hi = min(max_n, hi * 2)
    lo = 2
    while lo < hi:
        mid = (lo + hi) // 2
        if ci_half_width(sd, mid) <= target:
            hi = mid
        else:
            lo = mid + 1
    return lo


def bootstrap_ci(
    values: Sequence[float],
    *,
    seed: int = 0,
    resamples: int = 10_000,
    level: float = 0.95,
) -> tuple[float, float]:
    """Seeded percentile bootstrap CI for the mean.

    Deterministic for a given seed within a Python version; the Mersenne
    Twister stream behind ``random.Random`` is not a cross-version contract.
    """
    if not values:
        raise ValueError("empty sample")
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    alpha = (1.0 - level) / 2.0
    lo = means[math.floor(alpha * (resamples - 1))]
    hi = means[math.ceil((1.0 - alpha) * (resamples - 1))]
    return lo, hi


def summarize(
    records: Iterable[PairedRecord], targets: Sequence[float] = DEFAULT_TARGETS
) -> PowerSummary:
    """Compute pilot CI and required n for each target half-width.

    Targets are given in percentage points (8 means 8 points = 0.08).
    """
    ds = [r.d for r in records]
    n = len(ds)
    if n < 2:
        raise ValueError("need at least 2 paired questions")
    mean_d = statistics.fmean(ds)
    sd_d = statistics.stdev(ds)
    hw = ci_half_width(sd_d, n)
    required = {t: required_n(sd_d, t / 100.0) for t in targets}
    return PowerSummary(
        n=n,
        mean_d=mean_d,
        sd_d=sd_d,
        ci_low=mean_d - hw,
        ci_high=mean_d + hw,
        half_width=hw,
        required_n=required,
    )


def render_markdown(
    summary: PowerSummary,
    *,
    targets: Sequence[float] = DEFAULT_TARGETS,
    bootstrap: tuple[float, float] | None = None,
    source: str = "",
) -> str:
    def pts(x: float) -> str:
        return f"{x * 100:+.2f} pts"

    lines = ["# Paired power check", ""]
    if source:
        lines.append(f"Source: `{source}`")
    lines += [
        f"Pilot size: **{summary.n}** paired questions",
        f"Mean paired difference: **{pts(summary.mean_d)}**",
        f"Pilot SD of paired differences: **{summary.sd_d:.4f}**",
        (
            f"95% CI (t): {pts(summary.ci_low)} … {pts(summary.ci_high)} "
            f"(half-width **{summary.half_width * 100:.2f} pts**)"
        ),
    ]
    if bootstrap is not None:
        lines.append(f"Bootstrap 95% CI (seeded): {pts(bootstrap[0])} … {pts(bootstrap[1])}")
    lines += [
        "",
        "## Required paired questions",
        "",
        "| Target 95% half-width | Required n (t-based) |",
        "| --- | ---: |",
    ]
    for t in targets:
        lines.append(f"| ±{t:g} pts | {summary.required_n[t]} |")
    lines += [
        "",
        "## Formula and assumptions",
        "",
        "```",
        "d_i   = compile_i - baseline_i            (per-question accuracy difference)",
        "d_bar = mean(d_i)",
        "s     = stdev(d_i, ddof=1)",
        "half_width(n) = t(0.975, n-1) * s / sqrt(n)",
        "n_required(target) = smallest n with half_width(n) <= target",
        "```",
        "",
        "- Two-sided 95% interval, paired by question; the pilot SD stands in for",
        "  the full-run SD.",
        "- Questions are assumed independent and the pilot representative of the",
        "  final bucket mix.",
        "- The pilot SD is itself noisy: round n up and re-check after the first",
        "  batch of the full run. Never change thresholds after seeing results.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])

    def positive_float(text: str) -> float:
        value = float(text)
        if value <= 0:
            raise argparse.ArgumentTypeError("must be positive")
        return value

    parser.add_argument("--input", required=True, help="pilot JSONL/CSV/JSON")
    parser.add_argument(
        "--targets",
        nargs="+",
        type=positive_float,
        default=list(DEFAULT_TARGETS),
        help="target 95%% half-widths in percentage points (default: 8 10)",
    )
    parser.add_argument("--seed", type=int, default=0, help="bootstrap seed")
    parser.add_argument("--no-bootstrap", action="store_true")
    parser.add_argument("--out", help="write Markdown here instead of stdout")
    args = parser.parse_args(argv)

    try:
        records = load_paired(args.input)
        summary = summarize(records, args.targets)
        boot = None
        if not args.no_bootstrap:
            boot = bootstrap_ci([r.d for r in records], seed=args.seed)
        markdown = render_markdown(summary, targets=args.targets, bootstrap=boot, source=args.input)
    except (ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.out:
        Path(args.out).write_text(markdown, encoding="utf-8", newline="\n")
    else:
        print(markdown)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
