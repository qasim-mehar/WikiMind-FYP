# Removal as re-derivation

Status: implemented in `src/wikimind/integrity/removal.py`, `ledger.py`, `drill.py`
(lane `p3-removal-rederivation`). No migration, no frozen-document change.

This document records the design and the decisions the code makes, including the
ledger-chain reconciliation and the retraction oracle.

## 1. What removal did before

`remove_document` took the writer lock, archived or retracted the document's
citation node, appended one node version, appended one empty ledger anchor, wrote
an event and a job, and then ran `scan_leaks` **after** the transaction closed.
It never touched the pages that depended on the removed claims: their edges,
ledger blocks and rendered text still carried the removed content. M6 was N/A
because no oracle existed.

## 2. Re-derivation (D2)

`tombstone` and `retracted` now run, in one writer-lock transaction:

1. **Status first.** The citation node moves to `archived`/`retracted` and a new
   immutable version is appended (`_append_status_version`), linked to the
   removal job through `node_versions.created_by_job`.
2. **Support overlay.** `excluded_claims` (in `ledger.py`) classifies every claim
   by its support documents: the claim's own document plus the documents of its
   citation node. A claim is *excluded* only when **every** support document
   belongs to a removed citation node. A claim with one live support document is
   never excluded.
3. **Provenance pruning.** For excluded claims:
   - an `edge_sources` row is deleted when its edge has at least one other live
     source;
   - an edge is deleted when all of its provenance is excluded (invariant 1: no
     edge may end with zero `edge_sources`). The full edge row and its cascaded
     source rows are recorded in the removal event.
   - `node_sources` rows pointing at the removed document are deleted from
     active pages; a page left with no source is marked `stale`, never deleted.
4. **Ledger anchor.** One derived anchor is appended through
   `append_ledger_batch`. Ledger blocks are never deleted (see §3).
5. **Re-render.** Every affected page (a page with an excluded ledger block, or
   whose current rendered text contains a removed claim) is re-materialised with
   `render.versions.materialize_version`, i.e. a new immutable version is
   appended and `current_version_id` advances. Nodes whose text is unchanged are
   reported as `unchanged`.
6. **Leak scan inside the lock.** `scan_leaks` and the paraphrase scan run before
   the transaction commits, so the report cannot describe a stale state.
7. **Audit.** `integrity.removal_completed` carries the full manifest
   (excluded claims and blocks, deleted edges and sources, pruned page sources,
   stale pages, re-rendered pages, leak counts, paraphrase hits, touched
   contradictions); `node.updated` is emitted per changed page and
   `integrity.lint_completed` for the scan. The job payload carries the summary.

Retraction additionally reports `contradicts` edges that involve the removed
claims. Contradictions are recorded, never resolved (project stance).

### What is kept

The document, channels, claims, ledger rows, and node history are kept. Removal
is not deletion: the reference node is a tombstone, and every write is a new
version.

## 3. Ledger semantics decision

**Decision: the ledger stays append-only; exclusion is a support overlay, not a
row deletion.**

Why: `ledger_blocks.id` is the hash slot of a project-global chain (the frozen
table has no hash column). Deleting a middle row necessarily breaks the chain
(position gap and a broken `prev` link), and the table is append-only by
contract. The removal event records what was excluded, and `verify_ledger`
reports `excluded_claims` / `excluded_claim_blocks` as counts. `verify-ledger`
therefore remains meaningful in both senses:

- the chain is intact (no block was mutated or deleted);
- the blocks that no longer constitute support are explicitly reported rather
  than silently counted as support.

`scan_leaks` splits raw ledger rows the same way: excluded claims are counted as
`ledger.excluded`, not as `leaks.ledger_claims`.

### Canonical vs unmanaged blocks

`chat/promote.py` writes claim blocks with `gen_random_uuid()` ids and per-node
positions starting at 0, while the canonical writer derives UUIDv8 ids in one
project-global chain. A chat promotion therefore used to make `verify-ledger`
fail.

The verifier now partitions each project's rows:

- **canonical** (`UUID.version == 8`): verified strictly, in position order,
  with recomputed hash links. Because the writer links to the greatest stored
  position, every canonical block is checked against all ids at the greatest
  lower position (a chat batch written first, or above the tip, does not break
  it); a gap only fails when a position between canonical blocks is empty.
- **unmanaged** (anything else, today only chat promotion): verified
  structurally only (claim blocks with claims, per-node positions `0..k-1`) and
  reported as a warning. They are explicitly **not** hash-chained.

This keeps tampering detectable: a modified canonical row keeps its version-8
shape and fails the hash check; a deleted canonical row leaves an empty
position (a position filled by an unmanaged row is not a gap); a truncated
tail is still caught by the event cross-check, which reads both
`UNIT_COMMITTED` and `REMOVAL_COMPLETED` block ids. Because the writer's
`ORDER BY position DESC LIMIT 1` has no tie-break, each canonical block is
verified against every id stored at the greatest lower position, not just the
previous canonical block.

**Recommended cross-lane fix (not editable from this lane):** route
`chat/promote.py::_apply_synthesis_locked` through
`append_ledger_batch(conn, project_id, node_id, [(node_id, claim_id), ...])`
under the writer lock it already holds. Once every writer is canonical, a
migration adding `UNIQUE (project_id, position)` would make the chain
structurally enforceable. That migration is **proposed, not added** (migrations
are outside this lane).

## 4. Restore (D5)

`restore_document` reverses a tombstone or retraction:

- refuses an `active` document, refuses `retracted` without
  `--include-retracted`, and cannot restore a hard-deleted node (resolution
  finds no citation node);
- reads the latest `integrity.removal_completed` manifest and replays it:
  deleted edges (with their original ids), `edge_sources`, and `node_sources`;
- appends a new `active` version and reactivates pages the removal marked
  `stale`;
- re-materialises the affected pages and emits `integrity.document_restored`.

Replay is guarded row by row: an edge is only re-inserted when both endpoints
still exist, and a re-derived page that was hard-deleted meanwhile is skipped
and counted instead of raising. Conflict-safe inserts (`ON CONFLICT DO
NOTHING`) tolerate a second restore attempt, but `restore_document` itself
refuses when the document is already active, so it is not retryable after a
partial restore; the event payload reports requested vs restored rows.

## 5. Leak scan

- Exact leaks: active pages sourcing a removed document, active edges with no
  live provenance, and non-excluded ledger rows. Counted as findings.
- Paraphrase leaks (`find_paraphrase_leaks`): documented heuristic over the
  current rendered text of `active` **and** `stale` pages (QA only excludes
  archived/retracted nodes, so a stale page is still answerable). A page is
  reported when it contains at least 80% of a removed claim's content tokens
  (stopwords dropped, at least 4 tokens). Hits are split by `kind`:
  `verbatim` when the removed text is present word for word (informational --
  a surviving twin legitimately keeps the sentence) and `paraphrase` when it is
  an unattributed rewording (warned). The heuristic is advisory: it flags for
  a human, it never deletes a claim.

## 6. Retraction oracle and drills

`src/wikimind/integrity/drill.py` contains six hand-authored drills: five core
drills (low/medium/high connectivity, a paraphrase trap, an edge-provenance
case) and one fresh drill authored after the repairs. The oracle is literal
data: each claim declares `survive`, `shared`, `excluded` or `leak`, and nothing
is computed from the system's provenance.

M6 = leaks + wrongly deleted, where a leak is an excluded claim still visible, a
paraphrase the scan missed, or a residual active leak the system itself still
counts; a wrongly deleted claim is a `survive` claim no longer supported or a
`shared` assertion whose text vanished or whose named twin claim is no longer
supported. Target is exactly 0.

Each drill also records cost: removal and the oracle are deterministic and make
no LLM calls, so `llm_calls = 0` and `shadow_cost_usd = 0.0`; wall time is
measured.

Run:

```sh
wikimind integrity drill --dsn "$WIKIMIND_DB" --json --seed 0
wikimind integrity drill --dsn "$WIKIMIND_DB" --keep-db   # keep the sandbox
```

The command creates a throwaway database from `wikimind_template` (or a plain
database on a superuser setup), migrates it, runs every drill, and drops it
unless `--keep-db`.

## 7. Known limitations (reported, not hidden)

- **Merged citation nodes.** Support is classified per document from all
  citation nodes that source it. Archiving a citation node shared by two
  documents makes both look archived. A claim is never excluded while any
  support document still has an active citation node, but a merge can
  over-classify. Fixing it needs a primary-document notion in `node_sources`
  (schema change). A document with more than one citation node is refused by
  removal rather than half-removed.
- **Restore is manifest-order dependent** when several documents were removed
  from the same edges. Each restore replays only its own latest manifest; if
  another still-removed document's manifest deleted an edge in between, that
  provenance row is skipped and cannot be recovered by restoring the first
  document later. Restoring in reverse removal order is correct.
- **Paraphrase heuristic evasion.** Synonyms, hyphenation and short claims can
  drop below the 80% token containment; the heuristic is advisory and
  documented, and drill expectations pin its boundary.
- **Slug/id reuse.** After duplicate deletion the `(project_id, slug)` row is
  gone, so a later compile could mint the same slug with a new id, against
  invariant 6. A `node_redirects` row cannot survive the node delete (FK
  cascade), so this needs a tombstone table or keeping the node row: proposed,
  not added.
- **`created_by_job` on re-rendered versions.** `materialize_version` has no
  parameter for it (render lane); only the removal status version is linked.
- **Stale marking** appends a status version (Ruling 14) and restore reactivates
  it the same way; the rendered text usually does not change.
- **No hard delete / filtered replay** is implemented; `duplicate` remains the
  only destructive mode.
- **`document add` writer-lock gap** (`compile/cli.py`) was reported by the
  prompt; it is outside this lane and does not affect the drills (they seed
  directly).
- **Unmanaged rows are not hash-chained** until the chat lane is changed. Any
  UUIDv4 claim block with per-node positions `0..k-1` is accepted with a
  warning, so an injected row is indistinguishable from a chat promotion.
- **Mixed-status documents.** `scan_leaks` treats a document as removed when
  *any* citation node is archived/retracted, while support classification uses
  all statuses. Removal refuses multi-node documents, so this needs manual
  state; merged nodes remain the documented limitation above.
