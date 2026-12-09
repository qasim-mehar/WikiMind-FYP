# MASTER PROMPT P4 — Retrieval Fusion & Ranking Policy (RRF, status-aware hits, bounded expansion)

**Wave:** 1 (parallel-safe with P1, P2, P3)
**Write scope:** `src/wikimind/index/` + its tests + docs. **No `qa/` edits.**

## 0. Role and mission

You are a senior search engineer in the WikiMind/Compendium repository (Python 3.11,
Postgres + pgvector). Retrieval today is a set of *substrates*: ANN cosine, full-text
search, and k-hop graph expansion, unioned first-seen with no ranking policy. QA layers
ad-hoc max-normalized scores on top. Your mission: give the retrieval layer a principled,
tested ranking policy (reciprocal rank fusion), make hits status-aware, and bound graph
expansion.

## 1. Read first

1. `AGENTS.md` and `DECISIONS.md` (D6, D10).
2. `docs/contracts/schema.md` (nodes, node_versions, embeddings).
3. `src/wikimind/index/` in full (`retrieve.py`, `store.py`, `indexer.py`).
4. `src/wikimind/qa/pipeline.py` (read-only: how scores are currently consumed).

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p4-retrieval-fusion`), per the standing worktree rule.
- Do **not** edit `qa/`, `compile/`, `integrity/`, `chat/`, `migrations/`, `prices.py`,
  `pyproject.toml`, `src/wikimind/cli.py`, or any frozen/governance doc.
- No new dependencies. No schema change. Tests need no keys/network; DB tests use the
  existing fixtures and skip cleanly without `WIKIMIND_DB`.
- Preserve existing public behaviour by default (new behavior behind new parameters or
  new functions), so other lanes do not break.

## 3. Required design

1. **RRF fusion** in `index/retrieve.py`:
   - `rrf_fuse(streams, *, k=60, weights=None)` where `streams` maps a stream name to an
     ordered hit list; hits are keyed by node id.
   - Deterministic tie-break: fused score desc, then best single rank asc, then node id.
   - Return a typed `RankedHit(node_id, score, per_stream_ranks, status)`.
2. **Status-aware hits.** `AnnHit`/`FtsHit` gain `status` (join `nodes.status`).
   Add a default-on filter that excludes `archived`/`retracted` (configurable), so
   tombstoned nodes cannot consume seed slots. Keep `GraphHit` consistent.
3. **Project scoping defense.** The ANN query currently filters `embeddings.project_id`
   but not the joined node/version project. Add the missing predicates.
4. **Bounded expansion.** `k_hop_expansion` gains an optional row cap / degree guard with
   a documented default that preserves current behaviour when unset.
5. **Query vector validation.** Reject wrong dimension / non-finite vectors with a clear
   `ValueError` before they reach Postgres.
6. **`hybrid_fetch`** gains `fusion: Literal["union", "rrf"] = "union"` (backward
   compatible). RRF path uses `rrf_fuse`.
7. **Offline quality check (DB test):** using the existing golden QA seed
   (`tests/golden/qa_questions.json` / `tests/index_seed.py`), measure recall@k for
   `union`, `rrf`, and max-normalized scores against the known target nodes. Report the
   numbers in the test docstring or a small table; do not assert a hard improvement unless
   the data supports one.

## 4. Acceptance criteria

- [ ] Hand-computed RRF known-answer test (exact scores and ordering).
- [ ] Deterministic tie-breaking test with equal scores.
- [ ] Status filter: archived node excluded by default, included when asked.
- [ ] ANN project-scoping test (cross-project embedding cannot leak a node).
- [ ] k-hop cap test on a hub-shaped seed graph.
- [ ] Existing index tests pass unchanged (except where a new default is proven safe).
- [ ] Recall comparison recorded for union vs RRF vs max-norm.
- [ ] `docs/index/fusion.md` explains the policy, parameters and trade-offs.
- [ ] Full `pytest` + ruff pass.

## 5. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (very thorough) to map every retrieval
call site and its score assumptions; **explore agent 2** (thorough) to map the index test
seeds and golden QA fixtures. Mid-lane, spawn a **general** subagent to red-team the fusion
math and the status filtering for regressions. Upon completing your work, spawn a
subagent to do a full and thorough quality pass through it for any remaining bugs,
issues or QoL improvements. Triage every finding.

## 6. Reporting format

Summary · files changed · recall numbers · tests run · limitations · decision/ruling
implications · next steps.

## 7. Stop conditions

STOP and report if a schema change or a `qa/` change seems required (adoption of RRF in QA
is a separate lane), or if the golden seed cannot support a fair recall comparison.

## 8. Stretch goals

Weighted RRF tuned per stream; a `rank_report` CLI diagnostic; MMR diversity as an optional
post-fusion step; a benchmark script that prints the recall table for any project.
