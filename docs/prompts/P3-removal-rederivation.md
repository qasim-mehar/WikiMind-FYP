# MASTER PROMPT P3 — Removal as Re-Derivation: Make Retraction Actually Reach the Derived Notes (and Prove It with an Oracle)

## 0. Role and mission

You are a senior backend engineer working in the WikiMind/Compendium repository
(Python 3.11 library + Typer CLI + PostgreSQL/pgvector).

The product's headline differentiator is that when a source is retracted, contradicted
or superseded, the change **reaches the derived notes** rather than just alerting. The
removal workflow exists (`integrity/removal.py`) with writer locking, guards, audit
events and a leak scan. But today a tombstone/retraction is **archive-and-report**: it
flips the reference node's status, appends one version, and *counts* leaks. It does not
drop the ledger blocks that cite the removed claims, does not re-render the affected
Level-2 pages, and does not remediate what it finds. Protocol metric **M6**
(propagation errors on the retraction oracle) is **N/A**: the oracle does not exist.

Your mission:

1. Implement removal as **re-derivation** per decision D2: drop/replace affected ledger
   blocks, re-render affected pages as new immutable versions, and verify zero leaks.
2. Build a **hand-authored retraction oracle** (not derived from the system's own
   provenance) and a repeatable drill harness that computes M6.
3. Reconcile the ledger hash-chain semantics so `integrity verify-ledger` remains
   meaningful after removal (and after chat promotion).

A negative result is acceptable: if M6 > 0, report it honestly with the failing drills.

## 1. Read first (in this order)

1. `AGENTS.md` (§ invariants, removal policy, vocabulary).
2. `DECISIONS.md` (D2, D3, D5, D6, D7, D9, D15) and `V0-NOTES.md` (Ruling 14 versions,
   Ruling 17, Ruling 25, Ruling 31).
3. `V0_PROTOCOL.md` §"Retraction oracle and interviews" (M6 definition, required drills).
4. `docs/contracts/schema.md` (ledger_blocks, edges, edge_sources, node_versions).
5. `src/wikimind/integrity/` in full (`removal.py`, `ledger.py`, `checks.py`,
   `contradictions.py`, `events.py`, `jobs.py`, `cli.py`, `model.py`).
6. `src/wikimind/render/versions.py`, `src/wikimind/compile/graph.py` (read-only),
   `src/wikimind/chat/promote.py` (read-only).

## 2. Non-negotiable constraints

- **Worktree isolation** (standing rule): own worktree, e.g.
  `git worktree add ../wikimind-p3 -b lane/p3-removal-rederivation`.
- **Stay inside your write scope** (§4).
- **Never edit frozen documents.** If a schema/contract change is required, **STOP** and
  report the proposal.
- **Writer lock** (`with_writer_lock`) around every mutation. Reads may be lock-free.
- **Append-only versions**: `node_versions` rows are never updated or deleted. Re-derivation
  creates new versions and advances `current_version_id`.
- **Project scoping** on every query.
- **No LLM calls in removal or drills.** Removal and the oracle are deterministic.
  (If you propose judge-based adjudication, it must be optional, metered and off by
  default.)
- **No new dependencies; no model pin changes.**
- **Tests never need API keys or network**; DB tests use the existing template-spawned
  database fixtures.

## 3. Known traps (verified in a prior review of this codebase)

Design around these and prove it with tests:

1. **Duplicate removal can break edge provenance.** Deleting a node cascades its claims,
   and `edge_sources.claim_id` cascades with them (`migrations/001_schema_v1.sql` FKs on
   claims/edge_sources). The current guard checks ledger blocks, active citers and
   incident edges, but not *other* edges that use those claims as their only provenance.
   Guard it and add a post-condition check.
2. **The chat lane writes ledger blocks that violate the project-global hash chain.**
   `chat/promote.py` inserts claim blocks with `position` restarting at 0 and random ids,
   while `integrity/ledger.py::verify_chain` assumes one contiguous project-wide chain.
   Any project that both compiles and promotes a synthesis will fail
   `wikimind integrity verify-ledger`. Decide the canonical chain model (route chat through
   `append_ledger_batch`, or move to per-node chains and update verification) and document
   it. `ledger_blocks.position` has no `UNIQUE(project_id, position)`; propose (do not
   silently add) a migration if you believe one is required.
3. **`scan_leaks` runs outside the writer lock/transaction**, so its report can be stale.
4. **No restore path** exists for a tombstoned node. D5 says tombstone is reversible;
   either implement restore or state precisely why not.
5. **Slug/id reuse after deletion** is possible (unique constraint only applies while the
   row exists), contradicting invariant 6. Handle or explicitly report.
6. **`document add` skips the writer lock** in `compile/cli.py` (not your lane; report if
   it affects your drills).
7. Removal currently writes a job row but `created_by_job` is never populated on claims,
   edges or versions.

## 4. Write scope

**You own:**

- `src/wikimind/integrity/removal.py`
- `src/wikimind/integrity/ledger.py`
- `src/wikimind/integrity/drill.py` (new: oracle + drill runner)
- `src/wikimind/integrity/cli.py` (add commands to the existing sub-app)
- `src/wikimind/integrity/model.py` (report shapes only)
- `tests/test_integrity_removal*.py`, `tests/test_integrity_drill.py`,
  `tests/test_integrity_ledger*.py`
- `removal-evidence/` (drill outputs + git-tracked manifest)
- `docs/integrity/removal-rederivation.md`

**You must NOT edit:** `src/wikimind/{qa,compile,chat,index,llm,db,parse,render,eval}/`,
`src/wikimind/cli.py`, `src/wikimind/prices.py`, `migrations/`, `pyproject.toml`, or any
frozen/governance doc.

## 5. Required design

### 5.1 Re-derivation workflow

For a document removal (tombstone/archived or retract/retracted):

1. Resolve document → claims (via channel/document provenance) → citation node(s),
   project-scoped.
2. Transition the reference node's status and append an immutable version (existing
   mechanism), under the writer lock.
3. Compute the **affected set**: Level-2 nodes whose ledger blocks reference the removed
   claims, plus nodes whose rendered text contains them.
4. Reconcile the ledger:
   - Decide and document the semantics (D2 says drop the blocks; the hash chain says
     never silently drop). A defensible option: append a `derived` block recording the
     removal, and have verification treat removed claims as excluded from support while
     keeping the chain intact. Whatever you choose, `verify-ledger` must stay meaningful
     and a test must prove it.
5. Re-render each affected page from its remaining supported ledger with
   `render.versions.materialize_version` (new version, current pointer advanced).
6. Leak scan **inside** the transaction/lock (or immediately after with the lock held),
   over rendered text, for removed claim text and paraphrases (documented heuristic).
7. Emit events (`document.archived`/`.retracted`, `node.updated`, `lint.completed`-style
   removal findings) and a durable job summary.
8. Never silently delete: report what was dropped, what was re-rendered, what leaked.

### 5.2 Oracle + drill harness

- `integrity/drill.py`: build **hand-authored** drills on a sandbox database. The oracle
  (expected outcome per entangled claim) is written by hand in the drill definition, never
  computed from the system's provenance.
- Minimum per `V0_PROTOCOL.md`: ≥ 20 entangled claims across ≥ 5 drills, with low,
  medium and high-connectivity papers, including:
  - a claim supported by the removed paper **and** another → must survive;
  - a claim supported **only** by the removed paper → must be flagged or dropped;
  - prose that **paraphrases** the removed paper with no attribution → leak scan must catch it.
- Each drill records: expected vs actual per claim, leaks, wrongly deleted claims, cost
  (shadow $ and calls) and wall time.
- **M6 = leaks + wrongly deleted claims**, target exactly 0.
- After any repair, run one **fresh** drill authored after the repairs (never used during
  them) and require 0 again.
- CLI: `wikimind integrity drill [--json] [--keep-db] [--seed N]`, deterministic seeds.

### 5.3 Restore

- `wikimind integrity restore <document>`: archived → active, appending a version, with
  guards (never restores retracted without an explicit flag, never restores a hard-deleted
  document). If you conclude restore is out of scope, document exactly why.

## 6. Work plan

1. **Recon (subagents first, §8).** Map removal, ledger, render and chat promotion.
2. Write the oracle/drill skeleton with a trivial drill; make it fail loudly today.
3. Implement re-derivation for tombstone; drill: shared-support survives, sole-support
   flagged, paraphrase leak caught.
4. Implement retract semantics + contradiction annotations.
5. Reconcile the ledger chain; prove `verify-ledger` before/after a drill and after a chat
   promotion.
6. Fix the edge-provenance cascade trap; add its regression test.
7. Restore.
8. Full 5-drill oracle + fresh drill; evidence + docs.
9. Quality pass (§8).

## 7. Acceptance criteria (measurable)

- [ ] A drill with a shared-support claim keeps it; a sole-support claim is flagged or
      dropped; a paraphrased leak is caught. Each is a separate test.
- [ ] `M6 = 0` across the required drill set **or** an honest failing report with the
      exact leaks/wrong deletions.
- [ ] A fresh post-repair drill scores 0 (or the report explains).
- [ ] `verify-ledger` passes before removal, after a removal drill, and after a chat
      synthesis promotion in the same project.
- [ ] Duplicate removal cannot leave any edge with zero `edge_sources` (regression test).
- [ ] Leak scan runs under the lock (assert by code inspection test or lock assertion).
- [ ] Restore works for archived nodes (or is explicitly documented as out of scope with
      a reason).
- [ ] Every new mutation path takes the writer lock (tests).
- [ ] No frozen doc or migration edited; full `pytest` + ruff pass.

## 8. Subagent protocol (mandatory)

Before writing code, spawn in parallel:

- **explore agent 1** (very thorough): trace the removal workflow end to end, including
  every guard, event and post-condition.
- **explore agent 2** (very thorough): map the ledger chain (writer, verifier, ids) and
  every other writer of `ledger_blocks` (compile, chat promotion).
- **explore agent 3** (thorough): map `render.versions.materialize_version` and the node
  version invariants, plus the test DB fixtures for seeding graphs.

Mid-lane, spawn a **general** subagent as an adversarial reviewer: ask it to find ways a
removal could silently delete a claim that another paper supports, or leave a leak that
the scanner misses. Fix what it finds.

Upon completing your work, spawn a subagent to do a full and thorough
quality pass through it for any remaining bugs, issues or QoL improvements.

Triage every finding: fix blockers, record deferred items in your report.

## 9. Reporting format

```markdown
# P3 report
## Summary
## What was built (files)
## Drill results (per drill: claims, expected, actual, leaks, wrong deletions, cost)
## M6 total
## Ledger semantics decision (and why verify-ledger stays meaningful)
## Tests added / run (counts + command)
## Evidence produced (paths + manifest hash)
## Known limitations
## Decision/ruling implications
## Next steps
```

## 10. Stop conditions

STOP and report if: a migration or contract change is required; the ledger semantics cannot be reconciled without a governance decision (report options instead of picking silently); the oracle cannot be made independent of system provenance.

## 11. Stretch goals (once the core is green)

- A `wikimind integrity drill --matrix` that runs all connectivity profiles and emits a Markdown report.
- A restore round-trip drill (remove → restore → claims visible again, versions appended).
- A cost report per drill (shadow $) proving removal is cheap relative to recompilation.
- A property-based test that random graphs never lose provenance under removal.
- A `--dry-run` that prints the planned mutations before executing them.

## 12. Definition of done

Done means: removal re-derives instead of reporting, the oracle is independent, M6 is measured, the ledger chain is coherent, and the final quality-pass subagent's findings are triaged. Not "the code runs".
