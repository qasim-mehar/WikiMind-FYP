# Evaluation lane: RAG baseline and paired V0 harness

This package (`src/wikimind/eval/`) closes the measurement gap recorded in
`LANE14-REPORT.md`: the compile arm was measured alone, so M1 and M2 were N/A.
It adds a strong hybrid-RAG baseline (Arm A) and a reproducible, blind, paired,
cost-metered harness over the frozen 150-question set in `lane14-evidence/`.

`V0_PROTOCOL.md` is the governing specification; `DECISIONS.md` wins on any
conflict. Nothing here changes the product engine, the schema, or a frozen
document.

## Commands

All commands run from the repository root with the project venv installed
(`pip install -e ".[dev]"`).

```bash
# 1. Faithfulness first: re-grade the stored Lane 14 answers offline.
#    Must print 78/150 PASS and reproduced=True (94 PASS / 56 REVIEW before
#    the 75 recorded overrides). No LLM call, no database, no keys.
wikimind eval run --grade-only

# 2. Whole pipeline with fake clients: chunk -> hybrid retrieve -> answer ->
#    validate -> grade -> paired bootstrap -> evidence + manifest.
wikimind eval run --dry-run

# 3. Live paired run (needs WIKIMIND_LIVE=1, provider keys, and a compiled
#    Postgres project). Budget is a hard shadow-cost cap.
WIKIMIND_LIVE=1 wikimind eval run --arm both --project v0-fixtures \
    --dsn "$WIKIMIND_DB" --budget-usd 5 --m3b

# 4. Regenerate REPORT.md, and the strict evidence manifest after staging.
wikimind eval report --evidence-dir eval-evidence/<run-id>
git add eval-evidence/<run-id>
wikimind eval report --evidence-dir eval-evidence/<run-id> --manifest
```

`--grade-only`, `--dry-run` and `--arm` are mutually exclusive. Live answering
refuses to start without `WIKIMIND_LIVE=1`.

## Pipeline

```
questions.json ──┬── Arm A (baseline)                        ──┐
                 │   channels.raw_text -> chunks               │
                 │   BM25 + dense -> RRF -> rerank -> context  │
                 │   rag-baseline-v1 prompt -> Gemini drafter   │
                 │                                             ├──> AnswerRecord
                 └── Arm B (compile)                          ──┘        │
                     answer_question() unchanged                         │
                     (graph traversal + qa-v0 prompt)                    │
                                                                        v
                                      deterministic Ruling 25 rubric -> verdicts
                                                                        │
                                      paired bootstrap (M1, M2, buckets)
                                                                        │
                                     config/answers/verdicts/summary/REPORT
```

### Baseline arm (`chunking.py`, `baseline_retrieve.py`, `baseline_answer.py`)

- **Chunking** is paragraph-aware: windows capped at 1,200 chars, at most
  800 chars minimum target for a paragraph break, ~12% overlap snapped to word
  boundaries. Every chunk carries `document_id`, `document_slug`, `channel_id`,
  exact character offsets and a deterministic 16-hex `chunk_id`
  (`sha256` of document slug + channel id + start + end with the repository's
  `\x1f` separator). Chunking exists only inside the eval package: the product
  engine keeps its no-chunk vocabulary.
- **Lexical** retrieval is Okapi BM25 in pure Python (`k1=1.5`, `b=0.75`).
- **Dense** retrieval embeds each chunk once per run through the existing
  `Embedder` protocol and scores by cosine in-process. `EmbeddingCache` can
  persist vectors as deterministic JSONL for resumable live runs.
- **Fusion** is reciprocal rank fusion (`k=60`); ties break by first appearance
  and then id, so no ranking depends on set iteration order.
- **Reranking** is pluggable: deterministic MMR (default) or an optional LLM
  reranker over the top-N with the pinned drafter, metered and capped at
  `top_n`. MMR min-max normalizes the fused scores so relevance and diversity
  are on comparable scales.
- **Context** assembly is greedy under an explicit character budget and takes
  whole chunks only: the rendered size never exceeds the budget, and a cited
  chunk is always fully visible to the model.
- **Answering** uses the pinned `rag-baseline-v1` prompt. Chunks are XML-escaped
  and wrapped in `<untrusted source="retrieved-chunks">` (D4/D8). The JSON
  payload carries `answer`, `sufficient`, `citations[{chunk_ref,
  document_slug}]`; citations use `[doc:<slug>#<chunk_id>]`. Neither arm's
  prompt solicits verbatim quotations; quoted spans are checked only when the
  model produces them.
- **Validation** is deterministic: every cited chunk must have been supplied,
  slugs must agree, and every quoted span must be a whitespace-normalized
  substring of a cited chunk. Problems are recorded, never fixed silently.

### Compile arm

The harness calls `wikimind.qa.pipeline.answer_question` with the production
defaults (`ann_k=20`, `hops=1`, `claim_cap=150`, hub ranking on) and the same
metered clients. The engine is not modified and never sees baseline chunks.

## Fairness contract

1. Both arms answer the same frozen questions with the same answer model
   (`gemini-3.1-flash-lite`), the same judge for M3b
   (`nvidia/nemotron-3-ultra-550b-a55b:free`, priced at its paid twin per
   Ruling 11), and the same `CostMeter`.
2. The baseline sees only `channels.raw_text` chunks. It never sees compiled
   pages, claim ledgers, or the WikiMind QA prompt.
3. The compile arm runs the existing engine unchanged and never sees baseline
   chunks.
4. Per-question arm order is shuffled with the seeded RNG and recorded in the
   run summary. The M3b judge prompt contains no arm identity (blind), and
   judgment order is shuffled with the same seed.
5. The protocol's 8-hour tuning budget per arm is recorded in `config.json`
   (`tuning_budget_hours_per_arm`) alongside actual hours passed on the CLI.
   The harness does not pretend hours were spent.
6. The baseline is not a strawman: hybrid lexical + dense retrieval, RRF,
   reranking, and a context budget comparable to the compile arm's claim block.
   The default 25,000-character budget is calibrated from Lane 14: the mean
   cited claim text is ~101 chars, so a 150-claim block with wrappers is
   ~25.4k chars.

### Arm-appropriate M3a

M3a is "the cited passage exists and contains the quoted span" (V0_PROTOCOL).
For the baseline the passage is the chunk text supplied to the model. For the
compile arm the harness checks ref resolution, slug agreement and quoted spans
against the distilled claim text supplied to the model; source-anchor
containment against `channels.raw_text` additionally needs the database and is
covered by `wikimind integrity verify-answer`. The summary records both the
cited-passage anchor rate and the citing-answer verified rate.

### M3b

The same non-Gemini judge answers the same entailment question for a seeded,
**per-arm stratified** sample of cited evidence. The judged claim is the answer
sentence carrying the citation, with citation tokens replaced by
`[citation]` so the arm cannot be inferred from the prompt; the passage is the
evidence text the answering model saw (chunk for the baseline, distilled claim
for the compile arm). Rates are reported per arm as well as pooled. The prompt
is blind to arm identity; arm tags exist only in the cost ledger metadata.

## Known measurement caveats

- **Answer-key bias (favours the compile arm).** The frozen key was authored
  against the compiled claim store, so a correct raw-text RAG answer to
  S030/S031/S032/S035/C012/C014 is graded FAIL. Sensitivity intervals
  excluding those ids are reported.
- **Rubric fragility (favours the longer-evidence arm).** The stored rubric
  satisfies many questions with one incidental short number; strict mode
  removes evidence text and enforces numeric boundaries for new answers, but
  grade-only mode must stay faithful to 78/150.
- **Tuning asymmetry.** The compile arm's retrieval defaults were iterated
  against golden questions over the same corpus (Ruling 26); the baseline is
  new. Actual tuning hours are recorded, not enforced.
- **Single pass.** The protocol asks for three runs per arm and a blind 20%
  human audit; at n~82 the M1 bootstrap half-width is near the 10-point
  threshold. Treat one run as directional.
- **Unanswerable questions** do not enter M1/M2 by protocol; their paired diff
  appears in the per-bucket table.
- **M3a/M3b granularity.** The compile arm's source-anchor containment lives in
  `integrity verify-answer`; M3b passages differ in length by arm (chunk vs
  distilled claim) and are reported per arm.
- **`sufficient` is the pre-verification flag** returned by `answer_question`;
  the harness records removed unverified citations as a problem so a
  post-strip answer cannot pass silently.
- Dry-run shadow cost is $0 by construction (fake models are priced at zero);
  the budget-stop path is covered by a unit test, not by the dry-run evidence.
- The unmetered-call guard covers the baseline answer and M3b paths; embedding
  calls rely on the injected embedder being metered.

## Metrics

- **Grading rubric**: a faithful re-implementation of
  `lane14-evidence/judge_answers.py` (same stop list, target-token extraction,
  `need` rule, and per-`expected` branches) for grade-only reproduction. New
  answers are graded in **strict mode**: content tokens must appear in the
  answer text (never the cited-evidence blob), numeric tokens must match
  exactly with word boundaries, and an empty target falls back to the key's
  probes. This is the Lane 14 B-16 lesson applied without touching the stored
  reproduction.
- **M1** = paired difference (compile minus baseline) on multi-hop and
  contradiction questions; **M2** = the same on single-hop questions.
  `M1_with_aggregation` is a sensitivity view over the protocol's full
  90-question outcome mix (multi-hop + contradiction + aggregation), because
  the frozen question mix defines the 30-question bucket as "contradiction or
  aggregation". Aggregation is also reported in the per-bucket table.
- **Answer-key bias**: the frozen Lane 14 key was built from the compile arm's
  claim store (DEVIATIONS A-3/A-4), so six non-unanswerable questions are keyed
  `honest-insufficient` even though raw text may contain the answer. The
  summary reports `M1_excluding_key_biased` / `M2_excluding_key_biased` next to
  the primary numbers; the frozen key is never edited.
- **Bootstrap**: 10,000 resamples, percentile interval, `random.Random(7)`
  by default, indices `int(0.025 * B)` and `int(0.975 * B) - 1` - the Lane 14
  convention. L is the lower bound, U the upper bound; the M1 decision row is
  WIN (L >= +10), PARITY (0 <= L < +10), INCONCLUSIVE (L < 0 <= U), LOSS
  (U < 0). The protocol's M2 and M3b overrides are listed next to the row.
- New answers have no human override layer, so a rubric REVIEW is counted as
  FAIL (the protocol counts unanswered as FAIL). Questions where one arm has no
  non-error answer (for example after a budget stop) are excluded from the
  paired statistics and listed as `excluded_ids`, never graded as wrong. The
  stored Lane 14 run is the only place where the 75 recorded overrides apply.

## Cost, budget, resumability

- Every model/embedding call goes through `CostMeter`; the baseline answer path
  refuses a drafter call that emitted no cost event. Call sites reuse existing
  canonical prefixes (`qa.rag_answer`, `qa.rag_rerank`, `judge.m3b_entailment`,
  `embed.baseline`); `cost.py` is not edited.
- `--budget-usd` is a hard cap on shadow cost: the harness stops cleanly
  between questions, keeps partial answers, and records
  `budget_stopped: true`.
- Answers are append-only JSONL checkpoints. Re-running the same run id reads
  the latest row per question, skips successful answers, and retries errored
  ones; a crash or 429 never loses completed work.

## Evidence and manifest

Contents vary by mode:

- `grade-only`: `config.json`, `summary.json`, `REPORT.md` (no answers, no
  verdicts, no manifest - nothing was generated).
- `dry-run` / live: `config.json`, `answers-<arm>.jsonl`, `verdicts.jsonl`,
  `summary.json`, `REPORT.md`, and for dry runs a `SHA256SUMS.txt` in
  `manifest_mode: "dry-run"`.

The manifest generator asserts every listed path is git-tracked
(`git ls-files`) before writing, per Ruling 31; the dry-run exception is
recorded in the summary. Real evidence is staged first and then manifested
strictly with `wikimind eval report --manifest`. Resumed runs report both the
per-answer shadow total (from the checkpoint rows) and the current session's
meter total; the M3b figure is session-only.

## Limitations

- The frozen V0 corpus is four fixture documents; this harness does not
  measure M4 (cost per paper), M6 (propagation errors), M7 (interviews) or
  M8 (ledger share). Those need the 40-50 paper corpus, the retraction oracle
  and interviews from `V0_PROTOCOL.md`.
- A live run needs a compiled Postgres project, the embedder extra, and
  provider keys; none of that is exercised by the offline suite.
- M3b's compile-arm passage is the distilled claim, not the raw anchor quote,
  because the harness does not read the corpus at judge time. Both arms are
  judged against the evidence text their answer model actually saw.
- Judge calls are non-deterministic even at temperature 0; M3b is a sample
  with a recorded seed, not a deterministic gate.
- Tuning hours are operator-recorded; the harness cannot verify them.
