# P9 — Human-in-the-loop validation kit: build report

Lane: `lane/p9-validation-kit`. Write scope: `docs/validation/`,
`validation-evidence/`, `tools/validation/`, `tests/test_validation_kit.py`.

## Summary

The V0 evidence is self-graded: no human blind audit, no power check, no
interviews. This kit does the machine work so the human can do the judgment:

- **Blind audit:** a seeded, stratified sampler that turns stored answers
  into a blinded Markdown/CSV sheet plus a sealed `key.json`, an analysis
  script that reports agreement, Cohen's kappa (binary and 3-class),
  per-bucket breakdown and disputes, and a Ruling 25 rubric with the exact
  criteria and worked examples.
- **Power check:** a paired-difference power calculator (Student-t CI,
  seeded bootstrap, required-n table for ±8/±10 points) and a procedure for
  deciding the question count before the full run.
- **Interviews:** a field-ready M7 script (consent, verbatim core
  questions, behavioural probes, scoring sheet, synthesis template,
  final-only disclosure) plus a recruitment/notes-hygiene protocol.
- **Evidence conventions:** what goes in `validation-evidence/`, naming,
  and the Ruling 31 git-tracked manifest rule.

Nothing here fabricates a human label or marks an audit done on the human's
behalf.

## Files

| Path | Purpose |
| --- | --- |
| `tools/validation/__init__.py` | Helper package marker; states the no-product-imports rule. |
| `tools/validation/sample_audit.py` | Seeded stratified sampler; generic JSONL mode and Lane 14 adapter; blinded sheet + sealed key; leak scan. |
| `tools/validation/analyze_audit.py` | Joins a filled sheet to the key: agreement, Cohen's kappa, per-bucket stats, disputes. |
| `tools/validation/power_check.py` | Paired power check: t-based CI, seeded bootstrap, required n for target half-widths. |
| `tests/test_validation_kit.py` | 37 tests: determinism, blinding, allocation, kappa with known values, power minimality, CLI errors, interview-script rule. |
| `docs/validation/README.md` | One-page human checklist (the 5 things, in order). |
| `docs/validation/audit-protocol.md` | Step-by-step blind audit procedure, anchoring/tie/dispute rules, time estimate. |
| `docs/validation/audit-rubric.md` | Ruling 25 criteria, PASS/FAIL/INSUFFICIENT definitions, M3a checks, worked examples. |
| `docs/validation/power-check.md` | How to run the 20-question pilot, what to record, how to decide before the run. |
| `docs/validation/interview-script.md` | Field-ready M7 script with consent, scoring sheet, synthesis template, final-only disclosure. |
| `docs/validation/interview-protocol.md` | Recruitment (≥3 outside network), leading-question avoidance, notes hygiene, synthesis. |
| `validation-evidence/README.md` | What goes in the evidence directory, naming, manifest rule, what must not go there. |

The original `docs/v0/interview-script.md` is untouched (it is outside the
write scope); the refined script lives at `docs/validation/interview-script.md`.

## How to run

All commands from the repository root, Python 3.11 (`.venv`), stdlib only.

### Blind audit

```sh
# 1. sample (Lane 14 evidence; seed chosen and logged first)
python -m tools.validation.sample_audit \
    --lane14 lane14-evidence --n 30 --seed 20261208 \
    --out validation-evidence/audit-2026-12-08 \
    --key-out /tmp/sealed/audit-2026-12-08-key.json --strict

# or generic answers JSONL + optional answer key
python -m tools.validation.sample_audit \
    --answers answers.jsonl --answer-key answer_key.json \
    --n 30 --seed 20261208 --out /tmp/audit

# 2. the human fills audit_sheet.csv (human_verdict, human_notes)

# 3. analyse
python -m tools.validation.analyze_audit \
    --sheet validation-evidence/audit-2026-12-08/audit_sheet.filled.csv \
    --key /tmp/sealed/audit-2026-12-08-key.json \
    --out validation-evidence/audit-2026-12-08/audit_report.md \
    --json-out validation-evidence/audit-2026-12-08/audit_report.json
```

The sampler never reads verdicts into the sheet: only question, answer and
cited evidence are rendered; arm, bucket, agent verdict, draft verdict,
override and expected status live in `key.json` (written `0600`).

### Power check

```sh
python -m tools.validation.power_check --input pilot.jsonl --seed 42
# optional: --targets 8 10 --out power-report.md --no-bootstrap
```

Pilot input is one JSON object per paired question:

```json
{"id": "P01", "baseline": 0, "compile": 1}
```

Formula: `half_width(n) = t(0.975, n-1) * sd(d) / sqrt(n)`;
`n_required(target)` is the smallest n meeting the target. Assumptions are
documented in `docs/validation/power-check.md` and in the module docstring.

### Tests

`tools/` is not on the pytest path, so `tests/test_validation_kit.py`
inserts the repository root into `sys.path` before importing the helper
package. Run:

```sh
.venv/bin/python -m pytest tests/test_validation_kit.py -q
.venv/bin/python -m ruff check tools/validation tests/test_validation_kit.py
.venv/bin/python -m ruff format --check tools/validation tests/test_validation_kit.py
```

## Leakage check

An adversarial subagent was asked to de-blind a real 30-row sheet generated
from `lane14-evidence/` (seed 20261208), predicting each row's PASS/FAIL
from the sheet alone before opening the sealed key.

- **Result: 18/30 = 60%.** Chance is 50%; the majority-class baseline is
  56.7% (the key is 13 PASS / 17 FAIL). That is +1 row over the trivial
  baseline; one-sided binomial p ≈ 0.18 against chance (≈ 0.43 against the
  majority baseline) — not distinguishable from either.
- **No explicit metadata cue survived:** no original question IDs, no arm or
  system tokens, no model/provider names, no override history, no HTML
  comments, no formatting or whitespace differences that tracked a verdict.
- **Implicit cues are weak:** citation presence, refusal language and answer
  length did not predict the verdict. The strongest latent prior is bucket
  inference from question wording (the bucket mix and per-bucket rates are
  strongly skewed), which is why the protocol now explicitly forbids
  grading to a bucket prior.
- **The seal is procedural, not cryptographic.** The answers are verbatim
  evidence files, so anyone with repository access can text-match a row to
  its source and read the verdict; and a key co-located with the sheet is one
  `cat` away. Mitigations applied: `--key-out` writes the key elsewhere, the
  protocol tells the auditor to treat the repository as off-limits and
  recommends a second person holding the key, and the leak scan now also
  checks for original IDs and bucket names.

## Quality pass and disposition

A second subagent reviewed every file against the P9 spec. Findings were
triaged and the substantive ones fixed:

- **Blocker:** `required_n` was conservative but not minimal (it returned 11
  where 7 sufficed). Fixed with a grow-then-binary-search; parametrized
  minimality tests added.
- **Hardening:** UTF-8-BOM sheets from Excel are accepted; duplicate sheet
  rows are rejected; unknown verdicts name their row; `--key-out` cannot
  overwrite the sheet; reserved key fields cannot be overridden by input
  metadata; NaN and out-of-range pilot values are rejected; user errors
  print one line and exit 2 instead of a traceback; Markdown/JSON writes
  force LF on Windows; `--strict` is documented as still writing artifacts
  for inspection.
- **Docs:** INSUFFICIENT wording (binary vs 3-class kappa), interview
  scoring time and committable identity fields, M7-vs-audit PASS rule,
  single key path, and the Ruling 31 manifest command now includes the
  mandatory `git ls-files --error-unmatch` assertion.

## What the human must still do

1. Grade the 30-row audit sheet (2–3 h) without opening `key.json`.
2. Adjudicate the disputes (and any INSUFFICIENT rows), appending an
   adjudication file; never edit the filled sheet.
3. Run the 20-question paired pilot and freeze the full-run question count
   **before** the run.
4. Recruit and conduct 5 interviews (≥3 outside the network) and score M7.
5. Commit the human artifacts with a manifest.

## Limitations

- Lane 14 is a single arm with no paired baseline data, so the power check
  cannot be computed from it; the tooling is ready but the pilot must be
  run when both arms exist.
- The lane14 audit samples only final answers; failed attempts and
  `answers/window1` are excluded by design.
- Blindness is by convention, not construction: the key protects verdicts
  from casual peeking, and repository access can defeat it through verbatim
  answer matching. The protocol mitigates this with a sealed key held
  elsewhere and an explicit no-repo rule; a truly sealed audit needs a
  sanitized corpus copy or an auditor without repository access.
- Grading sufficiency needs read-only corpus access; a sheet alone is not
  enough to decide whether a target is present or absent.
- If multiple arms are sampled together, prose style can leak the arm; the
  sampler does not normalize style.
- The CSV is untrusted LLM output opened in a spreadsheet: a cell starting
  with `=`, `+`, `-` or `@` may be treated as a formula. Open it in a
  viewer/editor that does not evaluate formulas, or sanitize it first.
- Cross-version byte-identity of the bootstrap is not guaranteed (the
  seeded RNG stream is stable in practice, not contractual); the sampler
  and sheet ordering are hash-based and cross-version stable.
- M7 scoring is inherently judgmental: "time lost or error caused" is
  recorded as quotes and audited at H2, not computed.
- No second-rater mode or bootstrap of human-vs-agent agreement yet (both
  are stretch goals).

## Next steps

- Run the audit on the full two-arm answer set once it exists, then
  compare human-vs-agent kappa per bucket.
- Add two-rater mode and a bootstrap of the agreement estimate if the
  first audit shows substantive disputes.
- Use the interview synthesis to decide RE-WEDGE vs PROCEED under the V0
  decision table.
