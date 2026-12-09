# MASTER PROMPT P10 — Freshness, Verification & Trust Lifecycle (make `stale` real)

**Wave:** 2 (run after P3 merges; both touch `integrity/cli.py`)
**Write scope:** `src/wikimind/integrity/freshness.py` (new), `src/wikimind/integrity/verification.py` (new), `src/wikimind/integrity/cli.py`, `tests/test_integrity_freshness.py`, docs.

## 0. Role and mission

You are a senior engineer in WikiMind/Compendium. The schema defines node status `active | stale | superseded | archived | retracted` and the spec promises `stale_after` and `verified` trust signals, but no code ever sets `stale`, records verification, or derives a trust tier from evidence. Freshness is a headline promise ("your synthesis stays current"). Your mission: implement a deterministic freshness model, a human-only verification record, and a derived trust tier, without adding a mutable confidence column.

## 1. Read first

`AGENTS.md` · `DECISIONS.md` (D6, D13, D15) · `V0-NOTES.md` (Ruling 14 versions, Ruling 25) · `docs/contracts/schema.md` (nodes, node_versions, documents, events) · `src/wikimind/integrity/` (checks, events, model, cli) · `src/wikimind/render/versions.py` · `PROJECT.md` §7 and §12 (read §7 two-graph distinction carefully).

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p10-freshness-trust`).
- Do **not** edit `qa/`, `compile/`, `chat/`, `index/`, `render/`, `db/`, `migrations/`, `prices.py`, `pyproject.toml`, root `cli.py`, or frozen docs.
- Writer lock before mutations; project scoping everywhere.
- No schema change. Freshness is computed; verification is an append-only event; trust is derived. If you conclude a column is unavoidable, STOP and report.
- Every query filters by `project_id`.
- Tests need no keys/network; DB tests use existing fixtures.

## 3. Required design

### 3.1 Freshness (computed, not stored)

- `freshness_score(...)` → deterministic float in [0,100] from documented inputs: age of the node's latest version, age of the newest supporting source (`documents.ingested_at` or equivalent), corroboration count (`node_sources` distinct documents), contradiction count (`contradicts` edges), verification events, and a volatility class (`hot|warm|cold`, configurable per project or CLI). Use a documented decay curve (e.g. exponential half-life per class); no randomness; pure function.
- `classify(score, thresholds)` → `fresh | due | stale`.
- `sweep(conn, project_id, ...)` → findings + optional transition: append a new node version (via the existing render/materialize path if it is in scope? it is not) or update `nodes.status` with an appended `events` row. Prefer an event-only report plus an explicit `--apply` that sets `nodes.status='stale'` with an event. Status is a node column; updating it is allowed by the lifecycle, but every change must emit an event.
- Report only by default; `--apply` mutates under the writer lock.

### 3.2 Verification (human/process only)

- `record_verification(conn, node_id, actor, at, note=None)` → append a `node.verified` event (extend the closed event allow-list in `integrity/events.py` if it lives there and is editable in scope; otherwise document the required extension).
- `record_unverification(...)` → `node.unverified`.
- Agents may call these only with an explicit actor (`human:<id>` or `process:<id>`); no implicit agent verification.
- `verified_at(node_id)` derives from the latest verification event.

### 3.3 Trust tier (derived)

- `trust_tier(node)` → `high|medium|low` from source count/credibility signals, contradiction edges, verification status, and status (`archived/retracted` ⇒ never high; document the exact table).
- Never store the tier. Expose it in the integrity report and (read-only) for QA later.

### 3.4 CLI (existing `integrity` sub-app)

`wikimind integrity freshness [--apply] [--thresholds ...] [--json]`,
`wikimind integrity verify <slug> --by human:<id> [--note ...]`,
`wikimind integrity trust <slug> [--json]`.

## 4. Acceptance criteria

- [ ] Freshness is a pure function with a hand-computed test table.
- [ ] Volatility classes change the half-life (test).
- [ ] `--apply` sets `stale` and emits an event, under the writer lock; a second apply is idempotent.
- [ ] Retracted/archived nodes can never be `fresh` high-trust (test).
- [ ] Verification requires an explicit actor; no default actor exists.
- [ ] Trust tier table is documented and tested for each branch.
- [ ] No confidence float is written anywhere.
- [ ] Full `pytest` + ruff pass; no migration.

## 5. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (very thorough) to map status transitions and every writer of `nodes.status`/`events`; **explore agent 2** (thorough) to map trust-relevant data (sources, contradictions, versions). Mid-lane, spawn a **general** subagent to attack the model: can an agent silently mark itself verified? can a retracted node look fresh? Upon completing your work, spawn a subagent to do a full and thorough quality pass through it for any remaining bugs, issues or QoL improvements. Triage every finding.

## 6. Reporting format

Summary · files · model table (inputs, curve, thresholds) · trust-tier table · tests · limitations · decision/ruling implications · next steps.

## 7. Stop conditions

STOP if a schema column is unavoidable, if the event allow-list cannot be extended in scope, or if freshness would require mutating node versions.
