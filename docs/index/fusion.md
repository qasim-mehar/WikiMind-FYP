# Retrieval fusion and ranking policy

Status: implemented in `src/wikimind/index/retrieve.py` (lane P4). QA adoption is a
separate lane; `qa/` is unchanged.

## What the substrates return

| Function | Stream | Score | Scale |
| --- | --- | --- | --- |
| `ann_search` | `ann` | cosine similarity | `[-1, 1]` |
| `fulltext_search` | `fts` | `ts_rank` | query-relative, unbounded |
| `k_hop_expansion` | `graph` | hop depth (ordering key) | integer `>= 0` |

The three scales are not comparable. Unioning them first-seen (the historical
`hybrid_fetch` behaviour) silently lets whichever stream is concatenated first
dominate; normalizing each stream to `[0, 1]` (the QA seed path's max-normalization)
compares an affine cosine map against a divide-by-max `ts_rank`, which is again
arbitrary. Both are order- and scale-sensitive.

## RRF

`rrf_fuse(streams, *, k=60, weights=None)` fuses ordered streams by rank:

```text
score(node) = sum over streams s containing node of  weight[s] / (k + rank_s(node))
```

- Ranks are 1-based over distinct hits; a node repeated in one stream keeps its
  best rank and does not consume a rank position from the next hit.
- `k` damps top-rank influence (60 is the standard default). Smaller `k` sharpens
  the winner; larger `k` flattens.
- `weights` optionally scales a stream; omitted streams weigh `1.0`. Weights must
  name existing streams and be finite and non-negative; a stream weighted `0` is
  skipped entirely.
- Terms are summed with `math.fsum`, so mathematically equal totals are
  bit-equal regardless of stream order and the documented tie-break applies.
- Ordering: fused score descending, then best single rank ascending, then node id.
  This is total and deterministic.
- Returns `RankedHit(node_id, score, per_stream_ranks, status)`.

RRF only uses rank, so it is robust to incomparable score scales and to one
retriever being overconfident. The trade-off is that it discards score magnitude:
a barely-relevant rank-1 hit counts as much as an exact match rank-1 hit.

`hybrid_fetch(..., fusion="union" | "rrf")` selects the policy. The default stays
`"union"` (first-seen `ann` → `fts` → `graph`) so existing callers are unchanged.
With `"rrf"`, `HybridHits.node_ids` is the fused order and `HybridHits.ranked`
carries the `RankedHit` list; the raw per-stream lists are still returned.
`rrf_k` and `rrf_weights` tune the RRF path.

## Status-aware hits

`AnnHit`, `FtsHit`, and `GraphHit` carry the node's `status`. All substrates take
`exclude_statuses`, defaulting to `("archived", "retracted")`:

- The filter runs in SQL **before** `LIMIT` for ANN/FTS, so tombstoned nodes cannot
  consume seed slots.
- Graph expansion filters the returned nodes; traversal is unchanged, so an
  excluded node can still bridge two included ones.
- Pass `()` to disable filtering. `stale` and `superseded` are never excluded by
  default: they survive but their status surfaces on the hit.

This changes the default behaviour of the shared substrates (previously nothing
was filtered). QA's downstream claim gathering already excluded these statuses,
so tombstoned pages never contributed claims; what changes is the retrieved set
itself. A tombstoned node can no longer be a seed or appear as a graph hit, but
traversal still bridges through it, so reachability through the returned set can
still change: this is not purely a seed-slot optimization. That is the intended
"tombstoned nodes cannot consume seed slots" behaviour; QA's own ranking policy
is untouched (RRF adoption in QA is a separate lane).

Note the HNSW caveat: filters are applied after index candidate selection, so a
corpus dominated by tombstoned rows can return fewer than `k` hits even though
eligible embeddings exist.

## Project scoping defense

The ANN query now pins the joined `node_versions` and `nodes` rows to the same
`project_id` as the embedding. The schema has no composite constraint forcing
those columns to agree, so a malformed cross-project embedding row could
otherwise surface a foreign node. The full-text node join was pinned the same
way.

## Bounded expansion

`k_hop_expansion` gains two optional caps, both `None` (unbounded) by default,
which preserves the original traversal exactly:

- `max_rows`: cap on the returned hit list, applied after the
  `(depth, node id)` ordering so shallow nodes are kept first.
- `max_degree`: cap on how many distinct neighbours a node may fan out through
  per hop, keeping the lowest neighbour ids.

Trade-off: a cap can drop a relevant node on a hub-shaped graph. The row cap
bounds the result size, not the recursive work; the degree guard bounds the fan
out during the walk, but it counts back-edges to already-visited nodes too, so
it is a safety valve rather than a guarantee of completeness. When both caps
are unset the recursive traversal (and its query plan) is unchanged; only the
status filter is always present.

## Query vector validation

`ann_search` (and therefore `hybrid_fetch`) rejects a query vector whose
dimension is not `EMBED_DIM` (384) or that contains NaN/inf, with a `ValueError`
before it reaches Postgres. See `validate_query_vector` in `index/store.py`.

## Offline recall@k comparison

`tests/test_index_recall.py` seeds one shared project from every `seed_claims`
text in `tests/golden/qa_questions.json` (the deterministic `FakeEmbedder` stands
in for the real embedder), asks each golden question, and measures mean recall of
its own concept nodes at k = 1, 3, 5, 10. One observed run:

| policy | k=1 | k=3 | k=5 | k=10 |
| --- | --- | --- | --- | --- |
| union (first-seen) | 0.0000 | 0.1333 | 0.2667 | 0.6167 |
| rrf | 0.3333 | 0.62–0.68 | 0.75–0.77 | 0.97–0.98 |
| max-normalized | 0.9500 | 0.9667 | 0.9667 | 0.9667 |

Caveats: this is a tiny, synthetic corpus (19 pages, 15 questions) with a
hash-based ANN stream - it is a directional check, not a benchmark. RRF values
are ranges over observed runs (union and max-normalized were stable); they shift
because equal-rank FTS ties break on random node version ids. What the data supports: RRF clearly beats the unranked union at
every k. Max-normalization scores highest here because it effectively defers to
the lexical stream when the ANN stream is noise; that advantage depends on one
stream being much stronger and is exactly what RRF is designed not to assume.
No hard improvement for RRF over max-normalization is asserted.
