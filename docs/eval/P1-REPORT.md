# P1 report - RAG baseline and paired evaluation harness

## Summary

Arm A (strong hybrid RAG baseline) and a reproducible, blind, paired,
cost-metered harness now exist in `src/wikimind/eval/`. Grade-only mode
reproduces Lane 14 exactly: **78/150 PASS** (94 PASS / 56 REVIEW before the 75
recorded overrides, zero per-id mismatches). A dry run exercises the whole
pipeline with fake clients. The live path runs both arms over the frozen
question set with the same answer model, judge and meter, and reports M1/M2
with paired bootstrap intervals.

No product-engine file changed; no schema, contract, dependency or frozen
document changed.

## What was built (files)

- `src/wikimind/eval/__init__.py` - pure exports.
- `src/wikimind/eval/chunking.py` - paragraph-aware chunking over `channels.raw_text`
  (800-1,200 char windows, ~12% overlap, exact offsets, deterministic
  document-scoped chunk ids).
- `src/wikimind/eval/baseline_retrieve.py` - pure-Python BM25, dense cosine,
  RRF, MMR and optional LLM rerankers, whole-chunk context assembly under a
  character budget, JSONL embedding cache with model/dimension metadata.
- `src/wikimind/eval/baseline_answer.py` - pinned `rag-baseline-v1` prompt,
  untrusted chunk wrapping, JSON payload, deterministic citation/quoted-span
  validator, unmetered-call guard.
- `src/wikimind/eval/metrics.py` - faithful Lane 14 rubric, strict grading for
  new answers, paired percentile bootstrap, M1/M2/sensitivity views, protocol
  overrides, key-bias identification.
- `src/wikimind/eval/harness.py` - grade-only, dry-run and live modes;
  append-only resumable checkpoints; budget cap; per-answer cost deltas;
  arm-order randomization; per-arm blind M3b; key-bias sensitivity; evidence
  writing; Ruling 31 manifest generator.
- `src/wikimind/eval/cli.py` + one mount block in `src/wikimind/cli.py` -
  `wikimind eval {run,grade,report}`.
- `tests/test_eval_{chunking,retrieve,answer,metrics,harness,cli}.py`.
- `docs/eval/README.md` - methodology, fairness argument, commands, caveats.

## Measurements

- Grade-only reproduction: **78/150** (expected 78/150); draft `{PASS: 94,
  REVIEW: 56}`, final `{PASS: 78, FAIL: 72}`; mismatching ids: none.
- Dry run: pass; 4 dry questions, 11 metered calls, $0 shadow (fake models are
  priced at zero), M1 n=1, M2 n=2, retrieval self-check hybrid recall = true.
- Eval tests: 96 passed. Full suite and ruff clean (see the run log in the
  handback message).

## Fairness argument (and what the red-team subagent found)

Both arms answer the same frozen questions with the same pinned answer model,
the same non-Gemini judge for M3b, the same `CostMeter`, and the same
deterministic rubric. The baseline sees only raw chunks; the compile arm runs
`answer_question` unchanged and never sees baseline chunks. Per-question arm
order is seeded and recorded; the M3b prompt neutralizes citation tokens so the
arm cannot be inferred, and rates are reported per arm.

The red-team agent found two blockers and many smaller issues. Triage:

- **Answer-key bias (blocker, frozen input).** The Lane 14 key was authored
  from the compile arm's claim store (DEVIATIONS A-3/A-4), so the baseline can
  be graded FAIL on questions raw text can answer. The key is frozen and was
  not edited; the harness now reports `M1_excluding_key_biased` /
  `M2_excluding_key_biased` and documents the bias.
- **Near-vacuous, evidence-length-sensitive rubric (blocker).** Grade-only must
  stay faithful, but new answers are graded in strict mode: answer-only content
  matching, exact numeric boundaries, deduplicated numbers, probe fallback for
  empty targets, and the stable token order that removes `PYTHONHASHSEED`
  dependence.
- **Fixed:** budget/missing/error rows excluded from pairing instead of graded
  wrong; metering and ledger failures re-raised instead of swallowed; budget
  object created before embeddings; compile-arm retrieval parameters actually
  passed and recorded; resumed-run cost totals reported from answer rows;
  CLI validation and error exits; embedding-cache metadata and corpus pruning;
  MMR score normalization; whole-chunk context (no invisible truncated tails);
  per-answer cost delta for the compile arm; resume refuses a changed config;
  answer-key digest pinned.
- **Recorded as deferred/limitations:** tuning overlap between Arm B's golden
  set and the frozen corpus; character-vs-token budget comparison (both arms'
  knobs are now exposed); single run and no blind human audit (the protocol
  wants 3 runs); unanswerable questions outside M1/M2; pre-verification
  `sufficient` flag; partial unmetered-call guard; M3b passage granularity.

## Tests added / run

- 96 eval tests across six files: chunk boundaries, overlap, trailing
  whitespace, unicode offsets, determinism; BM25 ranking and tie-breaks, RRF
  ties, MMR diversity/determinism, empty corpus, context budget, embedding
  cache; pinned prompt digests, untrusted wrapping, citation/quoted-span
  validation, metering, unmetered refusal; grade-only golden reproduction,
  strict-mode regressions, bootstrap known answers plus an independent
  implementation, bucket grouping, outcome rows; dry run evidence and manifest
  integrity, resume idempotence, config-mismatch refusal, budget stop, error
  exclusion, per-arm M3b, compile cost delta, tracked-manifest rejection; root
  CLI integration.
- Commands: `.venv/bin/python -m pytest`, `.venv/bin/python -m ruff check .`,
  `.venv/bin/python -m ruff format --check .`.

## Evidence produced (paths + manifest hash)

- `eval-evidence/grade-only-2026-12-09/` - manifest SHA-256
  `f22c4ef13bb09e5374b0b2fdef30299be2fee9046d637828b89bfc9a98726990`.
- `eval-evidence/dry-run-2026-12-09/` - manifest SHA-256
  `70a413694565557e49f7cdf4e44db76fa472533d5b0ed317b307742b15b85291`.
Both manifests were generated strictly (every path staged/git-tracked) and
verified with `sha256sum -c`.

## Known limitations

- Live answering was not executed here: no Postgres server, provider keys or
  embedder extra are available in this environment. The live path is
  documented and unit-tested, not run.
- The frozen corpus is four fixture documents; M4/M6/M7/M8 remain outside
  this harness.
- One run is directional; the protocol's three repetitions and blind human
  audit are still ahead.
- M3b is a sampled, non-deterministic judge measurement.

## Decision/ruling implications (contract changes needed? none expected)

None. No schema migration, contract change or new dependency was required.
The answer-key bias and single-run caveats are measurement notes for the
human, not decisions to amend.

## Next steps for the human

1. Review and merge `lane/p1-rag-baseline-eval` (agent does not merge main).
2. Run the live paired evaluation on a machine with the compiled project,
   keys and the embedder extra:
   `WIKIMIND_LIVE=1 wikimind eval run --arm both --project v0-fixtures --dsn ... --m3b`.
3. Consider the protocol's 3-run repetition and the blind 20% human audit
   before treating M1 as decisive.
