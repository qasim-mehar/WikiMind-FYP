# Lane 19 — DEVIATIONS.md

Append-only record of anything irregular during the reasoning-repair lane.

## Phase 0 — preconditions

- **P1 PASS.** Base `d362783d0c3cd8c825492866bcf87b7311e5cd63` verified as `origin/main` after
  `git fetch origin`; branch `lane/19-reasoning` created from that exact tip.
- **P2 PASS.** ruff check clean; ruff format clean; pytest DB 536 passed; pytest no-DB 371 passed
  / 165 skipped. Raw logs retained in this directory.
- **P3 PASS.** Frozen-file diff (`compile/`, `llm/cost.py`, `webapp/`, `migrations/`) empty.

## Phase 2 — corpus setup and halt

- **D-1 (no seeded fixture corpus in dev/sandbox).** `wikimind_l0`, `wikimind_l16_sandbox`,
  `wikimind_l17_sandbox`, `wikimind_l8`, `wikimind_l9_w3_12020` and `wikimind` were inspected
  read-only. None contains the four-document fixture corpus (the compiled 530-claim corpus exists
  only in `wikimind_live_l3`, which this lane forbids). Decision: create a fresh sandbox corpus from
  new source documents authored for this lane. This preserves the contamination ban: the probe
  domain is fictional and shares no entities, quantities or questions with the sealed exam.
- **D-2 (transient Gemini 503).** The first compile attempt failed on `503 UNAVAILABLE` (high
  demand) after three transport retries. No 429 at that point; retried.
- **D-3 (MANDATORY HALT — real HTTP 429, Ruling 7).** During a later compile, the OpenRouter judge
  returned `HTTP 429` / `code: 429`, `limit_source=openrouter_free_tier_daily`,
  `X-RateLimit-Limit: 50`, `X-RateLimit-Remaining: 0`, `X-RateLimit-Reset: 1795824000000`.
  Per the work card ("Real HTTP 429 → STOP immediately") and Ruling 7, the lane halted at that
  point. No further LLM call was made. The bounded retry loop in `setup_corpus.py` consumed the
  remaining free-tier judge quota; this is recorded as an error in lane planning, not a waiver.
- **D-4 (probe work not reached).** Probe authoring, SHA256 freeze, baseline, repair and post-repair
  measurement were not performed. No accuracy numbers are claimed. `LANE19-HALT-REPORT.md` records
  the exact state and spend. Resume requires governance direction.

## Resumption under the governance-authorized restart card

- **D-5 (worktree isolation).** A dedicated worktree `../wikimind-l19` was created on
  `lane/19-reasoning` before any action; the shared checkout was detached at the same tip so no
  concurrent agent can switch my branch underneath me. Standing rule §10 / card §3 obeyed.
- **D-6 (pre-flight state confirmed).** Before the first API call of the resumed session,
  `verify_state.py` read `wikimind_l19_sandbox` and found **2 compiled units, 23 claims**
  (6 documents, 6 channels, 27 nodes, 33 edges, 28 node_versions, 45 ledger_blocks). No rebuild.
- **D-7 (resumed compile).** Only the 4 pending units were re-run; `compile_project`'s unit
  short-circuit skipped the 2 committed ones. The judge proxy capped internal retries at one
  provider attempt and calls were paced at 1 s. Result: 4 units seen, 39 claims committed,
  **0 judge rejections, no HTTP 429**. Final sandbox: 6/6 units, 62 claims. Spend
  `+$0.066474600000` on that run.
- **D-8 (index).** 45 current node versions embedded into the sandbox (local embedder, $0 shadow).
- **D-9 (probe freeze / pre-baseline correction).** `probes.json` was frozen before any answer was
  generated. R16's `forbid` regex was corrected *before the first baseline call* so that a correct
  "no spectrometer was calibrated in 2024" answer would not be rejected; the re-frozen digest is
  `07f2dc39a6c0333397677a5098da9cf015de6e8582388e39b64c4473e09a7aa4`.
- **D-10 (grader bug and transient 503).** The first baseline run scored 13 PASS / 2 FAIL / 1 ERROR.
  R14's answer ("two retired stations") was marked FAIL because the grader only accepted the digit
  `2`; R10 hit a transient Gemini 503/timeout. The grader was fixed to accept English number words
  and a single 20 s orchestration retry was added for non-429 transient failures; the **entire
  baseline was then re-run with the same corrected runner** so both arms use identical grading and
  retry policy. Corrected baseline: 15 PASS / 1 FAIL / 0 ERROR. The single failure (R11) is a real
  arithmetic error: the answer summed the trial counts to 97 instead of 107.
- **D-11 (repair scope).** The repair is confined to `qa/`: new `qa/reasoning.py` plus a
  default-off `reasoning_loop` parameter in `qa/pipeline.py`. The pinned `qa/prompts.py` is
  byte-identical to the merge base, so no `PROMPT-CHANGELOG.md` is required. `compile/`,
  `llm/cost.py`, `webapp/` and `migrations/` remain empty against the merge base `d362783`.
- **D-12 (post arm, no 429).** The post arm completed all 16 probes with 0 ERROR. No HTTP 429 was
  observed at any point in the resumed session, so the card's two-consecutive-429 STOP rule was
  never triggered. The only transient provider failures were one Gemini 503 and one read timeout
  during the corrected baseline; both were recovered by the single orchestration retry.
- **D-13 (honest negative result).** Baseline 15 PASS / 1 FAIL (0.938); post 15 PASS / 1 FAIL
  (0.938). The refinement fired (post used 57 ledger events vs 50 in baseline) but did not change
  any verdict. The persistent failure is R11, where the drafter summed eight trial counts to 97
  (baseline) and 96 (post) instead of 107. This is exactly the `PROJECT.md` §2 "live numeric
  aggregation across many pages" residual gap. No number was tuned after seeing results.
