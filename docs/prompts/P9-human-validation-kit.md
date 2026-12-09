# MASTER PROMPT P9 — Human-in-the-Loop Validation Kit (blind audit, power check, interviews)

**Wave:** 1 (parallel-safe: creates new docs/scripts/evidence only)
**Write scope:** `docs/validation/`, `validation-evidence/`, and a small pure-Python helper package `tools/validation/` (new; no product imports).

## 0. Role and mission

You are a research-methods engineer in WikiMind/Compendium. The V0 evidence is self-graded: no human blind audit, no power check, no interviews. The human must do that work, but it can be made *easy, blind and analyzable*. Build the kit: sampling, blinding, grading sheets, and the analysis script. You do the machine work; the human does the judgment.

## 1. Read first

`V0_PROTOCOL.md` (metrics, power check, interviews, oracle) · `LANE14-REPORT.md` and `lane14-evidence/` (questions, answer key, verdicts, overrides) · `docs/v0/interview-script.md` · `DECISIONS.md` (D11, D13) · `V0-NOTES.md` (Ruling 25 rubric).

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p9-validation-kit`).
- Read-only on all evidence dirs; never mutate `lane14-evidence/` or any frozen/code file.
- No new dependencies (stdlib only). No network. No API keys.
- The human is the decision-maker: never fabricate a human label, never mark the audit done on their behalf.
- Everything must be reproducible with a seed.

## 3. Required design

### 3.1 Blind audit kit

- `tools/validation/sample_audit.py`: stratified sample of N (default 30) answers across buckets (single-hop/multi-hop/contradiction/aggregation/unanswerable) from a stored answers JSONL + answer key. Output: a **blinded** sheet (Markdown + CSV) where arm/system identity, agent verdict, and override history are removed; question, answer, and cited evidence are kept; rows are shuffled with a seeded hash; a separate sealed `key.json` maps row → original record.
- Grading rubric sheet: the exact Ruling 25 criteria, PASS/FAIL/INSUFFICIENT with short definitions and 2 worked examples.
- `tools/validation/analyze_audit.py`: ingest the filled sheet + sealed key, output agreement with agent verdicts, Cohen's kappa, per-bucket breakdown, and a disputes list with the human's notes.
- `docs/validation/audit-protocol.md`: step-by-step for the human (time estimate, how to avoid anchoring, how to handle ties, what to do with disputes).

### 3.2 Power check kit

- `tools/validation/power_check.py`: from a pilot of 20 paired questions (or from stored paired data), compute the paired CI width and a table of required n for ±8/±10 points; document the formula and assumptions.
- `docs/validation/power-check.md`: how to run the pilot, what to record, how to decide before the full run (never after).

### 3.3 Interview kit

- Refine `docs/v0/interview-script.md` into a field-ready script (past behaviour only, no product pitch until the end), add a scoring sheet (pain confirmed = time lost or error caused), consent note, and a synthesis template mapping answers to M7.
- `docs/validation/interview-protocol.md`: recruitment (≥3 outside the network), notes hygiene, and how to avoid leading questions.

### 3.4 Evidence & index

- `validation-evidence/README.md`: what goes here, naming, and the rule that human-produced sheets are committed with a manifest (Ruling 31: only git-tracked paths).
- `docs/validation/README.md`: the one-page human checklist ("do these 5 things, in this order").

## 4. Acceptance criteria

- [ ] Sampler runs on `lane14-evidence/` and produces a blinded sheet + sealed key; the sheet contains no arm/agent-verdict fields (asserted by a test).
- [ ] Re-running with the same seed is byte-identical.
- [ ] Analysis script: synthetic filled sheet → expected agreement/kappa (unit tests with known values).
- [ ] Power-check table computed from a synthetic pilot with a documented formula.
- [ ] Interview script has no leading product description before the final section.
- [ ] No file outside the write scope changed.
- [ ] Full `pytest` + ruff pass (helper scripts are importable modules with tests under `tests/test_validation_kit.py` if `tools/` is not in the pytest path, document how they are tested).

## 5. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (thorough) to map the exact shape of lane14 answer/verdict/override files; **explore agent 2** (medium) to extract the Ruling 25 rubric and the protocol's power-check formula. Mid-lane, spawn a **general** subagent to try to de-blind the audit sheet (leakage check: does any field hint at the arm or the agent verdict?). Upon completing your work, spawn a subagent to do a full and thorough quality pass through it for any remaining bugs, issues or QoL improvements. Triage every finding.

## 6. Reporting format

Summary · files · how to run each script · leakage-check result · what the human must still do · limitations · next steps.

## 7. Stop conditions

STOP if de-blinding is unavoidable (e.g. answers contain arm-specific artifacts); report the leakage and propose a fix instead of pretending the sheet is blind.

## 8. Stretch goals

Two-rater mode with inter-rater agreement; a LaTeX/Markdown report template for the human audit; a bootstrap of the human-vs-agent agreement; an interview coding sheet with themes.
