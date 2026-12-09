# Freshness, verification and trust (P10)

This lane makes the lifecycle fields promised by `PROJECT.md` §12 real without
changing the schema: freshness is **computed**, verification is an
**append-only event**, and the trust tier is **derived**. There is no
`stale_after` column, no `verified` column and no mutable confidence column.

Code: `src/wikimind/integrity/freshness.py` (scoring, trust, sweep),
`src/wikimind/integrity/verification.py` (verification events), the P10
commands in `src/wikimind/integrity/cli.py`, the new event kinds in
`src/wikimind/integrity/events.py`, and `tests/test_integrity_freshness.py`.

## What is stored vs derived

| Signal | Where it lives | Persisted? |
| --- | --- | --- |
| Freshness score | computed from timestamps, provenance and events | **never** |
| Classification (`fresh`/`due`/`stale`) | computed | **never** |
| Trust tier (`high`/`medium`/`low`) | computed | **never** |
| Verification | `events` rows `node.verified` / `node.unverified` | yes, append-only |
| Stale transition | `nodes.status = 'stale'` + one `node.freshness_stale` event | yes, on `--apply` only |

No freshness score and no confidence value is written to the database. The
score appears only in the CLI report; the audit event records the
classification, volatility, thresholds, node version and the resulting trust is
always recomputed (thresholds are configuration, not a confidence value).

## Freshness model

`freshness_score(FreshnessInputs)` is a pure function in `[0, 100]`, rounded to
four decimals.

| Input | Source | Meaning |
| --- | --- | --- |
| `version_age_days` | current version's `created_by_job → jobs.created_at`, else `nodes.created_at` | age of the page's latest write |
| `newest_source_age_days` | newest first-ingestion time per distinct `documents.sha256` | age of the newest independent evidence |
| `source_count` | distinct `documents.sha256` over the page's `node_sources` | independent corroboration |
| `contradiction_count` | distinct `contradicts` edges incident to the page or citing a claim in its ledger | conflict |
| `verified_age_days` | latest applicable `node.verified` event (`node.unverified` clears it) | human/process check |
| `volatility` | `hot`/`warm`/`cold` (CLI flag or node-type default) | how fast the domain moves |

### Curve

```
half_life   = {hot: 30 days, warm: 180 days, cold: 730 days}[volatility]
governing   = max(version_age, newest_source_age)      # worst of the two
recency     = 100 * 0.5 ** (governing / half_life)
if verified: recency = max(recency, 100 * 0.5 ** (verified_age / half_life))
corroborate = min(10, 5 * (source_count - 1))          # 0 for memory pages
conflict    = min(40, 20 * contradiction_count)
score       = clamp(recency + corroborate - conflict, 0, 100)
```

The governing age is the **maximum** of the two ages: new evidence against an
un-recompiled page pulls it down, not up. Verification refreshes the recency
term only: it cannot erase a recorded contradiction, so a verified page with
two conflicts scores 60, not 100. Default volatility by node type:
`citation` cold, `entity`/`concept`/`synthetic` warm, `memory` hot.

Exact reference points: a warm page exactly one half-life old (180 days) with
one source scores exactly `50.0`; the same page verified today scores `100.0`;
a hot page at 30 days scores `50.0`.

### Classification

`classify(score, thresholds, status=None)`:

| Condition | Class |
| --- | --- |
| `score >= fresh_min` (default 70) | `fresh` |
| `score >= due_min` (default 40) | `due` |
| otherwise | `stale` |

Archived and retracted pages are never classified `fresh` (the fresh band is
capped at `due`): they are excluded from answers, not merely out of date. A low
score on a tombstone is still reported as `stale`. Thresholds are
configurable with `--thresholds fresh,due` and validated
(`0 <= due <= fresh <= 100`).

## Trust tier

`trust_tier(TrustSignals)` is derived by this ordered table (never stored):

| # | Condition | Tier |
| --- | --- | --- |
| 1 | status `archived` or `retracted` | `low` (never high) |
| 2 | `contradiction_count >= 2` | `low` |
| 3 | status not `active` | `medium` if it has a source, else `low` |
| 4 | exactly one contradiction | `medium` (contested is never high) |
| 5 | verified and `source_count >= 2` | `high` |
| 6 | `source_count >= 1` | `medium` |
| 7 | no source (memory page) | `low` |

The schema has no source-credibility field, so independent-source count
(distinct `documents.sha256`) is the only credibility signal available; that
gap is documented rather than invented.

## Verification

```
wikimind integrity verify <slug> --by human:<id> [--note ...] [--unverify] [--at ISO]
```

- The actor is **required** and must match
  `^(human|process):[A-Za-z0-9][A-Za-z0-9._@+-]*$`. `agent:*`, a bare name,
  `human:` with no identity, whitespace/zero-width identities, or an omitted
  `--by` are all refused. There is no default actor anywhere in the library or
  the CLI. The label is an audit identity, not an authentication boundary.
- A timestamp more than five minutes in the future is refused (clock-skew
  tolerance): a future-dated verification would otherwise sit at age zero,
  and therefore at full freshness, until that date arrived.
- Each call appends one event (`node.verified` or `node.unverified`) under the
  per-project writer lock. Rows are never updated or deleted.
- The event is **bound to the node version it checked** (`node_version_id`).
  Once the node has a newer current version, the verification no longer
  applies and must be repeated.
- `verified_at(conn, node_id)` is the timestamp of the latest applicable event
  in append order; a later unverification clears it. Reads require a
  well-formed actor before counting an event as a verification.
- Events carry `{node_id, node_slug, node_version_id, actor, at, note}` and are
  always read back scoped to the owning project.

## CLI

```
wikimind integrity freshness <project> [--apply] [--thresholds 70,40]
                                      [--volatility auto|hot|warm|cold] [--json]
wikimind integrity verify <slug> --by human:<id> [--note TEXT] [--unverify]
                                [--at ISO] [--project P] [--dsn DSN] [--json]
wikimind integrity trust <slug> [--project P] [--dsn DSN] [--json]
```

- `freshness` is report-only by default: stale `active` pages are findings
  (exit 1), due pages and already-marked pages are warnings. `--apply` marks
  stale `active` pages `stale` under the writer lock and emits one event per
  transition; the update is guarded by `status = 'active'`, so a second run is
  a no-op and a concurrent status change is never clobbered. Archived and
  retracted pages are never touched.
- `verify` and `trust` resolve a slug (or node UUID) within `--project`; without
  it the slug must be unique across projects, otherwise the command refuses
  with exit 2 rather than guessing.

## Limitations and governance notes

- `node_versions` has no timestamp column (contract gap), so version age uses
  the current version's job timestamp when present and `nodes.created_at`
  otherwise. `materialize_version` (the normal compile/render path) records no
  job id and `nodes.created_at` is never updated, so for ordinary pages this
  proxy is the page's **creation** age, not its latest-write age - a
  conservative over-ageing, not a guarantee of freshness.
- `documents.ingested_at` is the original insert time; it does not refresh on
  memo reuse.
- `contradicts` edges connect citation nodes, so a page's conflict count also
  follows `edge_sources → ledger_blocks`; incident edges alone would miss
  contradictions behind an L2 page.
- Source credibility is not modelled in the schema; the trust tier cannot use
  it yet.
- `--apply` writes `nodes.status` plus an audit event rather than appending a
  status version the way `integrity remove` does (Ruling 14's convention for
  status writes). Node-version writes are out of P10's write scope; the event
  is the audit trail for this transition. No node version is mutated.
- Verification does not automatically reactivate a `stale` page. The
  lifecycle transition `stale → active` after re-verification remains a
  separate action; freshness reflects the verification immediately, while the
  trust tier stays capped by status until the page is active again. Until a
  governed command exists, an operator can recover a page after recording a
  verification with
  `UPDATE nodes SET status = 'active' WHERE id = ... AND project_id = ... AND status = 'stale';`.
- Memory nodes are reported but never transitioned by `--apply`: the memory
  graph has its own decay/compaction lifecycle (`PROJECT.md` §7).
- `nodes.total`/`status.*` counts include tombstones; `class.*`/`trust.*` skip
  archived and retracted pages (counted separately under `skipped.*`).
- Because a status change from `integrity remove` appends a node version,
  it also invalidates prior verifications of that page (conservative: the
  rendered page changed).
- `superseded` is never written by any code path today, so the trust table's
  non-active branch is exercised only by tests.
- The `node.verified` / `node.unverified` / `node.freshness_stale` kinds were
  added to the closed event allow-list in `integrity/events.py`.

## Tests

`tests/test_integrity_freshness.py` covers: a hand-computed score table
(including verification-vs-conflict interaction), volatility half-life
differences and the CLI override, input validation (negative and non-finite
ages), classification boundaries and tombstone caps, threshold parsing, every
trust-tier branch, actor validation (accept and refuse, including homoglyph and
zero-width attempts), timestamp normalization and future refusal, the sweep
report/apply/idempotency sequence with event assertions, tombstone immunity,
append-only and project-scoped verification, verification version-binding and
UUID canonicalization, malformed-event tolerance, independent-source counting,
ledger-mediated contradiction counting, cross-project sweep isolation,
memory-node trust, transaction rollback when the audit event fails, derived-only
trust (no writes), contradiction caps, and CLI integration for `freshness`,
`verify` and `trust` including ambiguous-slug refusal, bad inputs and an
unreachable DSN.
