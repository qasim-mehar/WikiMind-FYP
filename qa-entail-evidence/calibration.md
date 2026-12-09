# P2 calibration — answer-time claim support

Machine-readable source: `calibration.json` (regenerate with `calibrate.py`).
Sample: `pairs.json` (built by `build_sample.py`). Labels: `labels_a.json`,
`labels_b.json`, `adjudicated.json`.

## 1. What was calibrated

Two support predictors against a labeled sample of citation pairs:

- **anchor** (deterministic): claim's stored `anchor_quote` contained in its
  source channel (the stored Lane 14 M3a result; the corpus DB is not available
  in this environment), then the lexical-overlap guard, then the no-content
  rule.
- **judge** (`qa-entail-v1`, the pinned non-Gemini OpenRouter judge): run after
  the anchor layer accepts a pair. The diagnostic column below runs the judge on
  every pair, including ones the guard rejects, so judge quality can be read
  independently of the guard.

## 2. Sample

- Source: `lane14-evidence/verification.json` (stored answers; the corpus was
  not re-run).
- 282 candidate (sentence, claim) pairs across 150 answers.
- Stratified deterministic sample of **48 pairs**: single-hop 12, multi-hop 12,
  contradiction 10, aggregation 8, unanswerable 6. Inside each bucket the
  sample is balanced between pairs below and at/above the lexical threshold
  (12 below, 36 above).
- Every stored citation in Lane 14 passed M3a (`anchored: true`), so this
  sample cannot measure anchor-containment failures; it measures the lexical
  guard and the judge.

## 3. Labels

- Rubric: `label_rubric.md` (SUPPORTED / UNSUPPORTED / UNVERIFIABLE).
- Two independent labeler subagents with deliberately different stances
  (A: strict evidence-first; B: reader-first, paraphrase-tolerant), each
  labeling all 48 pairs without seeing the other's output.
- Raw agreement: **0.979** (47/48). Cohen's kappa: **0.960**.
- One disagreement (`C015:c-e2c686bf6eac:249`) was adjudicated with the rubric
  and recorded in `adjudications.json`.
- Adjudicated distribution: 23 SUPPORTED, 24 UNSUPPORTED, 1 UNVERIFIABLE.
- **These are agent labels needing human spot-check. They are not human
  labels.**

## 4. Confusion matrices (rows = prediction, columns = adjudicated label)

Labels: S = SUPPORTED · U = UNSUPPORTED · V = UNVERIFIABLE.

### anchor

| pred \ label | S | U | V |
| --- | ---: | ---: | ---: |
| **S** | 23 | 16 | 0 |
| **U** | 0 | 0 | 0 |
| **V** | 0 | 8 | 1 |

- Precision 0.590 · Recall 1.000 (23/23) · FN rate 0.000.
- **Dangerous rate 0.640**: 16 of 25 pairs the labels reject were shown as
  supported. The anchor layer is permissive by design; it proves the passage
  exists, not that it entails the sentence.

### judge (available subset, 32 pairs)

| pred \ label | S | U | V |
| --- | ---: | ---: | ---: |
| **S** | 8 | 0 | 0 |
| **U** | 5 | 18 | 1 |
| **V** | 0 | 0 | 0 |

- Precision 1.000 · Recall 0.615 (8/13) · FN rate 0.385.
- **Dangerous rate 0.000**: the judge never marked a rejected pair as supported.
- It is conservative: 5 genuinely supported pairs were rejected.

### judge policy as shipped (all 48 pairs, cap counted as unverifiable)

- Precision 1.000 · Recall 0.348 · Dangerous rate 0.000.
- Recall here is dominated by the 16 pairs the free-tier daily cap prevented
  from being judged (they fail closed as UNVERIFIABLE), not by judge errors.

## 5. Cross-check against the Lane 14 M3b judgments

Six sampled pairs also carry an M3b judgment from Lane 14:

| pair | M3b | adjudicated | qa-entail judge | anchor |
| --- | --- | --- | --- | --- |
| C004:c-276a1ea04b43:240 | entailed | UNSUPPORTED | UNSUPPORTED | SUPPORTED |
| C009:c-e2c686bf6eac:244 | entailed | SUPPORTED | UNSUPPORTED | SUPPORTED |
| C015:c-e2c686bf6eac:249 | entailed | UNSUPPORTED | UNSUPPORTED | SUPPORTED |
| M004:c-7fac685e3560:89 | entailed | UNSUPPORTED | UNSUPPORTED | SUPPORTED |
| M031:c-1e346261a078:145 | entailed | SUPPORTED | SUPPORTED | SUPPORTED |
| U010:c-23d4ceb2da39:277 | entailed | SUPPORTED | UNVERIFIABLE | SUPPORTED |

M3b called all six entailed, agreeing with adjudication on only 3/6 — the
lenient direction that produced the 0.825 M3b result. The qa-entail judge
agrees with adjudication on 5/6.

## 6. Replay impact on stored answers

- **anchor (exact, all 150 stored answers / 276 cited pairs)**: 29 citations
  would be stripped (10.5%), and **2 answers** would flip to
  `sufficient=False`. Zero-citation answers are included in the flip count.
- **judge (capped to the sample, metered)**: 40 of 48 sampled pairs would be
  stripped. Projecting the judged-subset strip rate (0.75) per citation with an
  independence assumption gives ~44 answers flipped to insufficient. That
  projection is an **estimate**, not a measurement; it assumes strip events are
  independent within an answer and applies a sample drawn from 4-document
  answers to all answers.

## 7. Cost

- 32 metered judge calls (16 pairs rate-limited by the OpenRouter free tier).
- Shadow cost $0.05018220 at the paid-twin list price (Ruling 11); actual spend
  $0.00. Ledger: `judge_costs.jsonl`.

## 8. Limitations

1. **No corpus DB**: anchor containment is replayed from Lane 14's stored M3a
   result, not re-checked against `channels.raw_text`. The production SQL path
   is covered by unit tests, not by this calibration.
2. **Agent labels**: two subagents plus rubric adjudication, not humans. A
   human spot-check is required before acting on the kappa.
3. **Judge coverage**: 16/48 pairs were lost to the free-tier daily cap.
4. **One judge sample per pair**, temperature 0; no judge-variance estimate.
5. **Small, domain-specific sample**: 48 pairs from a 4-document corpus;
   confidence intervals are wide and not computed.
6. **Projection assumptions** for the judge replay (independence) are stated,
   not tested.
