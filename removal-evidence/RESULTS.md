# Recorded results

Captured 2026-12-09 against the sandbox PostgreSQL 18 + pgvector cluster
(`postgresql://wikimind@127.0.0.1:54322/postgres`). No API keys, no network, no
LLM calls.

## Drill suite (`drill-results.json`)

Command: `wikimind integrity drill --dsn "$WIKIMIND_DB" --json --seed 0`

| Drill | Connectivity | Mode | Oracle claims | M6 | Leaks | Wrongly deleted | Paraphrases detected | Pages re-rendered | Edges deleted |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| low-shared-support | low | tombstone | 5 | 0 | 0 | 0 | 0 | 1 | 1 |
| medium-multi-page | medium | retracted | 8 | 0 | 0 | 0 | 0 | 2 | 2 |
| high-hub | high | tombstone | 8 | 0 | 0 | 0 | 0 | 4 | 4 |
| paraphrase-trap | medium | tombstone | 6 | 0 | 0 | 0 | 1 | 2 | 2 |
| edge-provenance | medium | tombstone | 5 | 0 | 0 | 0 | 0 | 2 | 3 |
| fresh-post-repair | medium | tombstone | 6 | 0 | 0 | 0 | 1 | 2 | 2 |

**M6 total: 0** (38 oracle claims across 6 drills, including the fresh drill
authored after the repairs). Every drill reports `ledger_ok = true` and
`removal_ok = true`, and zero paraphrase false positives. `llm_calls = 0`,
`shadow_cost_usd = 0.0`.

## Negative control (`drill-negative-control.json`)

Re-derivation disabled (`materialize_version` returns `unchanged`,
`_prune_edge_provenance` is a no-op), all six drills including the fresh one:

| Drill | M6 | Leaks |
| --- | ---: | ---: |
| low-shared-support | 2 | 2 |
| medium-multi-page | 3 | 3 |
| high-hub | 4 | 4 |
| paraphrase-trap | 4 | 4 |
| edge-provenance | 4 | 4 |
| fresh-post-repair | 3 | 3 |

**M6 total: 20** (sum of the stored rows). The oracle is not tautological:
when the repair is removed, the drills fail loudly with the exact leaked
claims.

## Test verification

- `tests/test_integrity_removal*.py`, `test_integrity_ledger*.py`,
  `test_integrity_drill.py`: 58 passed.
- Full suite on the sandbox database: 798 passed (DB-backed and no-DB).
- `ruff check .` and `ruff format --check .`: clean.

## Regeneration

With a migrated database in `WIKIMIND_DB`:

```sh
wikimind integrity drill --dsn "$WIKIMIND_DB" --json --seed 0 > removal-evidence/drill-results.json
WIKIMIND_DB=... pytest tests/test_integrity_drill.py tests/test_integrity_removal.py \
  tests/test_integrity_removal_restore.py tests/test_integrity_ledger_chat.py -q
```
