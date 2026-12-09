# MASTER PROMPT P8 — Documentation Truth Refresh (AGENTS.md, README.md, README.dev.md)

**Wave:** 1 (parallel-safe: docs only)
**Write scope:** `AGENTS.md`, `README.md`, `README.dev.md`, and a drift report at `docs/DRIFT-REPORT.md`.

## 0. Role and mission

You are a technical writer-engineer in WikiMind/Compendium whose single job is to make the onboarding docs describe the checkout that actually exists. The repo has strong governance but the agent-facing docs have drifted (test counts, `serve/`, `web/`, cost_events, entailment sampling, the legacy-README warning). Wrong docs are worse than missing docs because agents act on them.

## 1. Read first

`AGENTS.md` in full · `README.md` · `README.dev.md` · `DECISIONS.md` (D14, D15) · `V0-NOTES.md` (Rulings 25, 28, 31, 32) · the actual tree (`find src tests migrations -type f`) · `git log --oneline -40` · `pyproject.toml` · `.github/workflows/ci.yml`.

## 2. Non-negotiable constraints

- Docs-only lane: do **not** edit code, migrations, tests, or frozen docs (`DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`, `PRE_REGISTRATION.md`, `docs/contracts/*`).
- Do not invent numbers. Every count must come from a command you ran, recorded with the command and the commit.
- Preserve the orientation-trap warning's *intent* (the legacy Next.js/MongoDB README lives only in git history) while correcting its *facts*.
- Keep the docs agent-oriented and concise; no marketing.

## 3. Known drift to reconcile (verify each)

1. `AGENTS.md` §0 says `README.md` is the legacy Next.js artifact. It was replaced on 2026-11-24 and now describes the Python engine; the legacy text survives only in git history.
2. `AGENTS.md` §0 says "no `package.json`, no Next.js code here". A new local Next.js demo exists at `web/` (demo data, not the legacy product) since 2026-12-07.
3. `AGENTS.md` §7 quotes 57 test files and 536 DB / 371+165 no-DB tests. The tree now collects 768 cases across 67 files. Re-run collection and record the date/commit.
4. `AGENTS.md` §7 says `serve/` does not exist yet (still true) but elsewhere implies Gate B status that may be stale. Check.
5. `AGENTS.md` says `integrity/` includes entailment sampling; entailment judging lives in the compile judge (`compile/stages.py`). `integrity/answers.py` only verifies claim existence/slug.
6. `AGENTS.md` says the app does not write `cost_events`; `integrity/costs.py` writes them when the mirror is enabled.
7. `AGENTS.md` lane table stops before lanes 18-21 and CRM-1 (P1-P7, D15). Add them from git history, or explicitly mark the table as historical.
8. `README.dev.md` says FastAPI/uvicorn are in the `dev` extra (they now are) while the Dockerfile comment says they aren't. Check and fix only the docs file.
9. `README.dev.md` worktree table lists L4 serve / L5 integrity from the old plan; reconcile with the current lane history or label it historical.
10. `AGENTS.md` §12 "operational state" is a snapshot; date-stamp it and mark it as of a commit.

## 4. Deliverables

- Updated `AGENTS.md`: correct §0, §7, lane history, stale claims, with a "last verified" date/commit.
- Updated `README.md` / `README.dev.md`: only where they are factually wrong or stale; they are already close.
- `docs/DRIFT-REPORT.md`: a table of every claim checked, verdict (true/stale/wrong), evidence command, and what you changed. Include claims you verified as *correct* so the audit is reproducible.
- A "how to keep this fresh" note: which commands to run before editing the counts.

## 5. Acceptance criteria

- [ ] Every numeric claim in the edited docs is reproducible by a recorded command.
- [ ] §0 describes the current checkout (legacy README in history; `web/` is a new local demo; `webapp/` is the real local interface).
- [ ] Test counts match a fresh `pytest --collect-only`.
- [ ] No frozen doc edited (git diff proves it).
- [ ] Drift report lists at least 10 checked claims with verdicts.
- [ ] Links and CLI commands mentioned in the docs exist.

## 6. Subagent protocol (mandatory)

Before editing, spawn in parallel: **explore agent 1** (very thorough) to audit `AGENTS.md` claim-by-claim against the tree; **explore agent 2** (thorough) to audit `README.md` and `README.dev.md`; **explore agent 3** (medium) to reconcile the lane history from git log and the reports. Upon completing your work, spawn a subagent to do a full and thorough quality pass through it for any remaining bugs, issues or QoL improvements. Triage every finding.

## 7. Reporting format

Summary · files · drift table summary · commands used · what remains uncertain · next steps.

## 8. Stop conditions

STOP if a needed correction would require editing a frozen document: write the proposed change in `docs/DRIFT-REPORT.md` and leave the frozen file untouched.
