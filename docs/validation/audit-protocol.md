# Blind audit protocol

The V0 evidence was graded by the agent that produced it. This audit is the
human check: a random, stratified sample of answers is re-graded by a human
who cannot see the arm, the agent verdict, or the override history
(`V0_PROTOCOL.md`: "A human audits a random 20% sample, also blind").

Default sample: **30 answers** out of 150 (20%), stratified across
single-hop, multi-hop, contradiction, aggregation and unanswerable. On a
future two-arm set of 300 answers the same 20% is 60: set `--n` accordingly.

## What you need

- `tools/validation/sample_audit.py` and the frozen answer set + answer key.
- `docs/validation/audit-rubric.md` (the Ruling 25 criteria).
- Read-only access to the stored corpus (the claims, or a claims export) so
  you can check whether a target is present or absent. Never open the
  verdict files to do this.
- A quiet block of 2–3 hours (two sessions of ~1 hour is better than one
  long one).
- A person or folder that holds `key.json` sealed until you are done. Do not
  open it. If possible, a second person runs the sampler and holds the key;
  the seed is reproducibility, not secrecy.

## Step by step

### 1. Freeze the sample (10 min)

Pick the seed **before** looking at anything and write down the exact
command and seed in a run log. Example:

```sh
python -m tools.validation.sample_audit \
    --lane14 lane14-evidence \
    --n 30 --seed 20261208 \
    --out validation-evidence/audit-2026-12-08 \
    --key-out /tmp/sealed/audit-2026-12-08-key.json
```

Re-running with the same seed is byte-identical; a different seed is a
different sample and may not be swapped in later. Do not re-sample because
the sheet "looks hard".

### 2. Set up blind conditions (5 min)

- Close agent verdict files (`verdicts.json`, `verdicts_draft.json`,
  `verdict_overrides.json`, `m3b_judgments.json`) and the answer key.
- The answers in the sheet are verbatim copies of files under
  `lane14-evidence/answers/`. Do not open that directory, and do not
  text-match a row against the repository: repo access defeats blindness
  even when the sheet itself is clean.
- Do not search the question text in the repository: it can lead to the
  answer key.
- Do not discuss a row with anyone who has seen the verdicts.
- Work from `audit_sheet.csv` only.

### 3. Grade every row (2–3 h)

For each row, in order:

1. Read the **question**.
2. Read the **answer** fully, including its citations.
3. Check the **cited evidence** against the claim it supports.
4. Decide with the rubric: `PASS`, `FAIL`, or `INSUFFICIENT`.
5. Write a one-line note in `human_notes`: the target found or missing, the
   citation that failed, or why it is unclear. Notes are the evidence that
   makes a dispute adjudicable.

Keep the answer visible while deciding, and decide one row at a time. Do not
go back and "harmonize" earlier rows with later ones.

### 4. Avoid anchoring

Anchoring is the main threat to a blind audit:

- Never open the sealed key or the agent verdicts mid-audit.
- Do not infer the bucket from the question wording and then grade to the
  bucket's expected result; grade the answer against the question. (Bucket
  is inferable from wording, and bucket verdict rates differ strongly, so
  this is the most tempting implicit cue.)
- Do not compare rows: each row is graded on its own.
- Take a break every 45–60 minutes; fatigue lowers the bar.
- If you already know a row's verdict from earlier work, say so in the
  notes; the analysis can flag it.

### 5. Ties and ambiguity

- Use `INSUFFICIENT` when the material genuinely does not let you decide
  (e.g. the answer is empty because of a provider error, or the cited text
  cannot be checked). Explain why in the notes.
- Do **not** use `INSUFFICIENT` for "I'm not sure but it feels wrong" — that
  is `FAIL` with a note.
- Ruling 25: an honest insufficiency **is a PASS** when the answer
  demonstrates the target is absent from the corpus. An insufficiency that
  merely gives up without checking the corpus is a FAIL.
- Never mark a row PASS because the agent marked it PASS. You are not
  checking the agent's label; you are checking the answer.

### 6. Disputes (after grading)

Run:

```sh
python -m tools.validation.analyze_audit \
    --sheet validation-evidence/audit-2026-12-08/audit_sheet.filled.csv \
    --key /tmp/sealed/audit-2026-12-08-key.json \
    --out validation-evidence/audit-2026-12-08/audit_report.md
```

The report gives agreement, Cohen's kappa, per-bucket breakdown, and the
disputes list. For each dispute:

1. Re-read the original answer and the human note.
2. Decide whether the human or the agent was right, or whether the rubric
   itself is ambiguous.
3. Append the adjudication to a separate file; never edit the original
   sheet.
4. If the disagreement is substantive, ask a second rater to grade the same
   row blind and report inter-rater agreement.

### 7. Commit the evidence

Commit the filled sheet, the report, and the adjudication to
`validation-evidence/` with a manifest (`SHA256SUMS.txt`), per the Ruling 31
rule. Keep the sealed key out of the repo until the sheet is committed.

## What invalidates the audit

- Opening the key/verdicts before finishing.
- Changing a row after seeing the analysis (append an adjudication instead).
- Presenting an LLM-generated label as a human label.
- Dropping rows because they are uncomfortable: report every graded row.

## Time estimate

| Step | Time |
| --- | --- |
| Freeze sample | 10 min |
| Blind setup | 5 min |
| Grade 30 rows | 2–3 h |
| Analyse + adjudicate | 30 min |
| Commit with manifest | 15 min |

## Checklist

- [ ] Seed chosen and logged before grading.
- [ ] Sealed key not opened during grading.
- [ ] All sampled rows graded with notes.
- [ ] Analysis run; disputes reviewed and adjudicated in a separate file.
- [ ] Evidence committed with a manifest.
