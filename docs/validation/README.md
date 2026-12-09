# Validation kit — human checklist

One page. Do these five things, in this order. Everything else in this
directory is reference material for the step you are on.

| # | Do this | Time | You need |
| --- | --- | --- | --- |
| 1 | **Prepare the blind audit.** Read `audit-protocol.md` + `audit-rubric.md`, then run `sample_audit.py` on the frozen answer set with the agreed seed. Keep `key.json` sealed. | 30 min | Answers JSONL / `lane14-evidence/`, answer key |
| 2 | **Grade the sheet.** Fill `human_verdict` (PASS/FAIL/INSUFFICIENT) and short notes for every row, without opening the key or the agent verdicts. | 2–3 h | `audit_sheet.csv`, rubric |
| 3 | **Analyse and adjudicate.** Run `analyze_audit.py`; read the disputes list; for substantive disagreements get a second rater or re-read the source. Record the final adjudication. | 30 min | Filled sheet + `key.json` |
| 4 | **Check power before the full run.** Run the 20-question paired pilot, feed it to `power_check.py`, and freeze the number of questions *now* (never after seeing full-run results). | 2–4 h | Pilot paired results, `power-check.md` |
| 5 | **Run the interviews.** Recruit 5 researchers (≥ 3 outside your network), use `interview-script.md` + `interview-protocol.md`, fill the scoring and synthesis sheets. | 5 × 40 min + recruiting | Consent, notes, script |

Then commit the human-produced artifacts to `validation-evidence/` with a
manifest (see that directory's README) and record the M7 / audit numbers in
the gate report.

Rules that never bend:

- The human is the decision-maker. No script may invent a human label.
- Do not unblind yourself before grading: no IDs, no buckets, no agent
  verdicts, no override history.
- Decide sample size and thresholds **before** the run, from the pilot.
- For interviews, a `PASS` requires past behaviour that cost time or caused
  an error; a polite "sounds useful" is not evidence. For the audit, use the
  Ruling 25 rubric (correct/sufficient answer, or honest demonstrated
  insufficiency).
