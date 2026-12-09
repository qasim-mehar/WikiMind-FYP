# Recorded results

## Drill suite -- first full run (before the oracle was extended)

Captured from `run_drills_in_sandbox(...)` on the sandbox database, before 8
additional oracle claims were added to strengthen coverage:

```text
low-shared-support m6= 0 leaks= 0 wrong= 0 residual= 0 paraphrase= 0 rerendered= 1 edges= 1 ledger_ok= True removal_ok= True
medium-multi-page  m6= 0 leaks= 0 wrong= 0 residual= 0 paraphrase= 0 rerendered= 2 edges= 2 ledger_ok= True removal_ok= True
high-hub           m6= 0 leaks= 0 wrong= 0 residual= 0 paraphrase= 0 rerendered= 4 edges= 4 ledger_ok= True removal_ok= True
paraphrase-trap    m6= 0 leaks= 0 wrong= 0 residual= 0 paraphrase= 1 rerendered= 2 edges= 2 ledger_ok= True removal_ok= True
edge-provenance    m6= 0 leaks= 0 wrong= 0 residual= 0 paraphrase= 0 rerendered= 2 edges= 2 ledger_ok= True removal_ok= True
fresh-post-repair  m6= 0 leaks= 0 wrong= 0 residual= 0 paraphrase= 1 rerendered= 2 edges= 2 ledger_ok= True removal_ok= True
M6 total: 0 claims: 30
```

## Final state (after extending the oracle)

- `tests/test_integrity_drill.py`: 12 passed (includes `test_drill_suite_scores_zero_m6`
  asserting M6 = 0 over every drill including the fresh one, and
  `test_drill_fails_loudly_when_rederivation_is_disabled` asserting M6 > 0 when the
  repair is disabled -- the oracle can fail).
- `tests/test_integrity_removal*.py`, `test_integrity_ledger*.py`,
  `test_integrity_drill.py`, `test_integrity_cli.py`, `test_integrity_checks.py`,
  `test_integrity_contradictions.py`, `test_integrity_events_jobs.py`,
  `test_chat_promote.py`, `test_render_versions.py`: 107 passed.
- Full suite with the sandbox database: all 786 tests passed (502 no-DB + 284 DB).
  After that run only formatting and two removal tests were added; the removal
  file was re-run green (15 passed).
- No LLM calls and no cost in any drill: `llm_calls = 0`, `shadow_cost_usd = 0.0`.

## Regeneration

With a migrated database in `WIKIMIND_DB`:

```sh
wikimind integrity drill --dsn "$WIKIMIND_DB" --json --seed 0 > removal-evidence/drill-results.json
WIKIMIND_DB=... pytest tests/test_integrity_drill.py tests/test_integrity_removal.py \
  tests/test_integrity_removal_restore.py tests/test_integrity_ledger_chat.py -q
```
