# MASTER PROMPT P5 — Compile Hardening: Run Exclusion, Crash Recovery, Channel Reconciliation

**Wave:** 1 (parallel-safe with P1-P4)
**Write scope:** `src/wikimind/compile/`, `src/wikimind/integrity/jobs.py`, their tests, docs.

## 0. Role and mission

You are a senior backend engineer in WikiMind/Compendium. The compile pipeline is
transactionally solid but operationally naive: two concurrent compiles on one project can
process the same units and pay twice; a crashed run stays `running` forever; re-parsing a
document after a parser change accumulates old + new channels and distills both; and
several provenance columns are never populated. Your mission: fix the run lifecycle and
the registration sharp edges without touching the writer-lock or ledger semantics.

## 1. Read first

1. `AGENTS.md` (single-writer rule), `DECISIONS.md` (D1, D2, D6), `V0-NOTES.md`
   (Ruling 14 versions, Ruling 17).
2. `docs/contracts/schema.md` (documents, channels, jobs, compile_runs, compile_units).
3. `src/wikimind/compile/` in full, `src/wikimind/integrity/jobs.py`,
   `src/wikimind/db/locks.py`, `migrations/003_compile_runs.sql`,
   `migrations/004_compile_units.sql`.

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p5-compile-hardening`).
- Write only in scope. Do **not** edit `qa/`, `integrity/removal.py`/`ledger.py`/`cli.py`,
  `chat/`, `index/`, `render/`, `migrations/`, `prices.py`, `pyproject.toml`, or frozen docs.
- No schema change. If a column/state is genuinely missing, **STOP** and report the
  migration proposal instead of hacking around it.
- Writer lock before mutations; project scoping everywhere; no new dependencies.
- Tests need no keys/network; DB tests use the existing fixtures.
- Do not weaken existing compile tests.

## 3. Known traps (verified in a prior review)

1. `compile/pipeline.py` creates a `jobs` row but never checks for an already-running job;
   LLM calls happen outside the writer lock, so two runs double-spend.
2. A killed run leaves `compile_runs.status='running'` and `jobs.state='running'`
   forever; heartbeats are only written at start/finish. `compile_runs` CHECK in
   `003` allows only `running/done/failed`; `jobs` allows `crashed`.
3. `register_document` inserts channels with `ON CONFLICT DO NOTHING` and never
   reconciles: changed parser output under the same parser name yields both channel sets
   and a double compile.
4. `claims.created_by_job` is always NULL even though a job row exists (the code comment
   is stale).
5. `is_anchored` unescapes XML entities but `locate_span` does not, so an accepted claim
   can store `anchor_span.basis = "not_found"`.
6. Candidate / neighborhood / claim prompt blocks have no character budget.
7. Per-unit rendering re-renders every touched node under the writer lock (N+1 queries).
8. Dedup compares only the draft against known text, not the final written text.
9. `_get_or_create_node` reuses `archived`/`retracted` nodes and never updates node type.
10. `compile/cli.py` `document add` registers without the writer lock, and a
    `typer.Exit` raised by `_connect` is caught by `except Exception`, printing a second
    error line.

## 4. Required design

1. **Run exclusion.** Before any LLM call, acquire a run-level guard for the project
   (a session-scoped advisory lock is acceptable; document the key namespace so it cannot
   collide with the writer lock). If another run holds it, exit with a clear message and
   a nonzero code. Add a test that holds the guard on a second connection and proves the
   second run refuses without spending.
2. **Crash recovery.** Refresh `heartbeat_at` periodically during a run. At startup,
   detect runs/jobs older than a documented threshold and mark them terminal
   (`jobs.state='crashed'`, `compile_runs.status='failed'` with a `stats.reason`), never
   deleting history. Test with a fabricated stale row.
3. **Channel reconciliation.** On re-registration: if the freshly parsed channels differ
   from stored ones and claims exist, **refuse loudly** with an actionable error
   (suggest a new project or a future parser generation); if no claims exist, replace
   them transactionally. Document the decision. Never silently accumulate.
4. **Provenance.** Thread the compile job id into `claims.created_by_job` (and any
   compile-owned insert with that column). Report the `node_versions.created_by_job` gap
   (render-owned) instead of editing render.
5. **Anchor span.** Unescape consistently; test an escaped-quote claim.
6. **Prompt budgets.** Add explicit per-block character budgets (candidate, neighborhood,
   claim) with deterministic truncation and a test.
7. **Render cost.** Materialize each touched node at most once per unit (collect, then
   render); measure before/after query counts with a test or a counter.
8. **Dedup.** Check the final written claim text against known texts too; document why
   semantic dedup remains future work.
9. **Node lifecycle.** If the resolved node is archived/retracted, do not attach new
   claims to it: mint a distinct slug or refuse with a clear error. Test it.
10. **CLI fixes.** `document add` takes the writer lock; re-raise `typer.Exit` before the
    broad handler.
11. **Stale comments.** Remove every comment that contradicts the code (job provenance,
    cost_events).

## 5. Acceptance criteria

- [ ] Concurrent-run test: second run refuses/waits; no duplicate LLM calls.
- [ ] Stale-run recovery test: `crashed`/`failed` terminal state with reason.
- [ ] Channel drift test: refusal when claims exist, replacement when none.
- [ ] `created_by_job` populated on new claims (asserted in a compile test).
- [ ] Escaped-anchor test stores a real span.
- [ ] Block-budget truncation test.
- [ ] Render-per-unit query count reduced and asserted.
- [ ] Archived-node attach test.
- [ ] `document add` lock test; no double error output.
- [ ] Full `pytest` + ruff pass; no migration added.

## 6. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (very thorough) to trace a compile run
end to end including jobs/runs writes; **explore agent 2** (thorough) to map every test
fixture and DB seed for compile; **explore agent 3** (medium) to audit `compile/cli.py`
against `ingest/flow.py` and `webapp/ingest.py` for lock/exit-code consistency. Mid-lane,
spawn a **general** subagent to red-team your concurrency design (two connections, two
processes, lock ordering). Upon completing your work, spawn a subagent to do a full and
thorough quality pass through it for any remaining bugs, issues or QoL improvements.
Triage every finding.

## 7. Reporting format

Summary · files · concurrency proof · measurements (query counts) · tests · limitations ·
decision/ruling implications · next steps.

## 8. Stop conditions

STOP if a migration is required for run states or channel generations, if run exclusion
cannot be done without changing the writer-lock contract, or if a fix would change
persisted IDs.

## 9. Stretch goals

Resumable runs from the last committed unit with a `--resume` flag; a run dashboard from
`compile_runs.stats`; a property test that a killed run never leaves a non-terminal row;
per-unit timing in stats.
