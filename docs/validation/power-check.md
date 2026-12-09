# Power check before the full run

`V0_PROTOCOL.md`: "About 100 paired questions give a confidence interval of
roughly 8 to 10 points either side. Before freezing, compute the real
interval from a pilot of 20 questions. If it is too wide for the +10
threshold, add questions before running, not after."

This page is the procedure. The tool is `tools/validation/power_check.py`.

## Why

The V0 decision statistic is `L`, the lower bound of the 95% CI on the
paired accuracy difference (Compendium − baseline). If the interval is too
wide, a real +10-point win can still show `L < 0` (INCONCLUSIVE) and the run
cannot reach a WIN row. The pilot estimates the width so the question count
can be frozen with eyes open.

## 1. Run the pilot

- Take **20 paired questions** with the same bucket mix as the full set
  (proportional: 5 single-hop, 8 multi-hop, 4 contradiction/aggregation,
  3 unanswerable for the current 150-question design).
- Run **both arms** on the same 20 questions, same settings as the full run,
  ideally 3 runs per arm to average out run noise.
- Judge each answer with the frozen rubric, blind to the arm.
- Record one line per question in `pilot.jsonl`:

```json
{"id": "P01", "bucket": "single-hop", "baseline": 0, "compile": 1}
{"id": "P02", "bucket": "multi-hop", "baseline": 1, "compile": 0}
{"id": "P03", "bucket": "contradiction", "baseline": 0.5, "compile": 0.5}
```

`baseline` / `compile` are per-question accuracies (0, 0.5 or 1 when
averaging three runs). `d = compile - baseline` may be supplied directly.
Use the same judge and rubric for both arms, and keep the judge blind.

Do not choose the pilot questions by looking at either system's output.
Use the frozen set (or a random stratified draw from it) and keep the pilot
questions out of the final analysis if the same questions are reused.

## 2. Compute

```sh
python -m tools.validation.power_check --input pilot.jsonl --seed 42
```

The script reports:

- mean paired difference and pilot SD,
- 95% CI half-width (Student-t),
- a seeded bootstrap CI for reference,
- required n for ±8 and ±10 points.

Formula:

```
d_i    = compile_i - baseline_i
d_bar  = mean(d_i)
s      = stdev(d_i, ddof=1)
half_width(n) = t(0.975, n-1) * s / sqrt(n)
n_required(target) = smallest n with half_width(n) <= target
```

Assumptions: questions independent; the pilot's SD represents the full
run; two-sided 95%; one paired difference per question; the t
approximation is adequate for the mean. The pilot SD is itself uncertain
(relative SE ≈ 1/sqrt(2(n-1)) ≈ 16% at n=20), so treat the required n as a
floor and round up.

## 3. Decide before the full run

Write the decision in the run log **before** the full run starts:

- Minimum: `n_full >= n_required(10)` from the pilot.
- Recommended: `n_full >= n_required(8)` (margin for the noisy pilot SD) and
  at least ~100, the protocol's design point. Note M1 pools only multi-hop
  plus contradiction/aggregation (90 questions in the frozen 150-question
  set), so 100 is a floor for the paired comparison, not a cap; the M1
  subset may need extra questions of its own.
- If the pilot cannot reach the target even at your budget, do not run and
  hope: reduce question-level noise (more runs per arm), use a less noisy
  judge, or accept a wider interval and the INCONCLUSIVE risk explicitly.

Freeze the question set and the number only after this. **Never** add
questions after seeing full-run results (that is the protocol's "fresh
questions" trap: post-hoc adds are no longer held out).

## 4. Worked example (synthetic)

Pilot of 20 with `d_i` having mean 0.05 and SD 0.22:

- half-width at n=20: `2.093 * 0.22 / sqrt(20) ≈ 0.103` (10.3 points)
- required n: **22** for ±10 points, **32** for ±8 points
- at the protocol's n=100 the half-width is **4.37 points** (comfortable)

If the pilot SD were 0.35 instead:

- required n: **50** for ±10 points, **77** for ±8 points
- at n=100 the half-width is **6.94 points** (inside ±8, with little margin)

At SD 0.40, n=100 gives 7.94 points: just inside ±8. So the 100-question
design is comfortable only while the paired SD stays below roughly 0.40;
above that, add questions before the run.

## 5. What not to do

- Do not compute the power check after the full run.
- Do not drop pilot questions because they were ties or awkward.
- Do not change the judge, rubric, or thresholds between pilot and run.
- Do not reuse the same questions for the pilot and the final analysis
  without saying so.
