# LANE 20 — Citation Faithfulness Repair (M3b)

**Branch:** `lane/20-faithfulness` · **Base:** `d362783d0c3cd8c825492866bcf87b7311e5cd63`
(verified unchanged: `main` and `origin/main` both at the base at dispatch) ·
**Date:** 2026-11-27

**Honest outcome:** the dominant failure mode is diagnosed and a focused,
quote-scoped prompt repair is landed with green static checks. The required
**re-measurement is BLOCKED** — the pinned non-Gemini judge returned a real
HTTP 429 (OpenRouter free-tier daily quota exhausted) and the Ruling 7 guard
halted all further judge calls. **No post-repair entailment rate is claimed.**
Do not merge this lane until a compliant fresh sample has been judged.

---

## Phase 0 — baseline

| Check | Result |
| --- | --- |
| Base commit | `d362783` — verified, not moved |
| Branch | `lane/20-faithfulness`, created from base, clean tree |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 201 files already formatted |
| pytest (DB, dev `wikimind_l0`) | **536 passed** |
| pytest (no DB) | **371 passed, 165 skipped** |
| Frozen diffs (base → lane) | empty for `DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`, `PRE_REGISTRATION.md`, `docs/contracts/`, `migrations/`, `src/wikimind/qa/`, `src/wikimind/llm/cost.py`, `src/wikimind/webapp/` |

Raw output: `lane20-evidence/pytest-baseline-{db,nodb}.txt`.

---

## Diagnosis — the 7 Lane 14 non-entailments

The 7 judgments in `lane14-evidence/m3b_judgments.json` were read once under
Ruling 32C. The sealed exam set was **not** used as a development target; no
prompt was tuned against its questions or answers.

| # | Question / ref | What the claim adds beyond its anchor quote | Mode |
| --- | --- | --- | --- |
| 1 | S029 · `c-baab1ede47dd` | `Exact Match (EM)` + `Natural Questions` (quote: only "the 44.5 that RAG-Sequence achieves") | over-specific wording |
| 2 | M023 · `c-baab1ede47dd` | same claim: dataset + metric absent from quote | over-specific wording |
| 3 | M018 · `c-c6a43b8b8b2f` | `RAG-Sequence`, "additional forward passes", "hypothesis probability"; quote names only "Thorough Decoding" | drift beyond passage |
| 4 | S027 · `c-d2677485567b` | `Wikipedia` added to "the December 2018 dump" | added entity |
| 5 | S008 · `c-76bd067114c9` | expands `softmax(QK T√dk )V` into `QK^T / sqrt(dk)` | notation/paraphrase loss |
| 6 | M032 · `c-c24e9f63c086` | `Transformer (big)` + `English-to-German` added to a training-time/hardware quote | added context |
| 7 | M050 · `c-69ab81c8acb4` | `RAG models` added to "406M trainable parameters from BART-large" | added entity |

**Dominant mode: 6 of 7 (86%) are claim over-specification / imported
context** — the claim asserts a detail that is true somewhere in the document
but absent from the ~30-word `anchor_quote` the M3b judge is shown. The 7th
(notation) is a distinct, minority mode and was **not** targeted separately.

### Root cause in the distill path

* `ANALYZE` sees the whole channel (up to 60k chars). Its rule 4 demanded a
  "standalone" claim, which the drafter satisfied by importing document
  context (dataset, metric, model, task) into the claim text.
* The stored `anchor_quote` remains a short verbatim substring (rule 3).
* The **internal** JUDGE in `compile/pipeline.py` grades the final claim
  against the **full passage** (`passage_block(channel_for_unit(unit), …)`),
  so over-specified claims pass the compile gate and are committed.
* The **external** M3b judge grades the claim against the **anchor quote
  alone**, so the same claims fail there. That asymmetry is the defect.

---

## Change landed (dominant mode only)

`src/wikimind/compile/prompts.py` — authorized by Ruling 32B, logged in
`PROMPT-CHANGELOG.md`:

1. `ANALYZE_PROMPT` rule 3 → quote-only rule: every named entity, number,
   dataset, metric, model, task, date and qualifier in the claim **must appear
   in `support_quote`**; include the detail in the quote verbatim or leave it
   out of the claim.
2. `ANALYZE_PROMPT` rule 4 → expand referents only with the exact entity
   string inside the quote; never import a longer name from elsewhere.
3. `ANALYZE_PROMPT` rule 7 → explicit quote-only check that overrides the
   wish to be more specific; notation is quoted, not reinterpreted.
4. `WRITE_PROMPT` rule 2 → the candidate's `support_quote` is the ceiling on
   specificity; drop details the quote lacks instead of restating them.

No schema, migration, model pin, cost code, QA, webapp, or governance file was
touched. `COMPILE_PROMPT_VERSION` intentionally stays `compile-v0` — forcing
regeneration of the sealed corpus is not authorized by this lane.

`tests/test_compile_prompts.py`: golden digests updated for the two changed
prompts only, per that test's own documented procedure:
ANALYZE `f3fdb519…9416a8`, WRITE `d6454aff…a558`, JUDGE unchanged
`2b56cc42…40589`.

---

## Re-measurement — BLOCKED by Ruling 7 guard

Harness: `lane20-evidence/measure.py` (adapted from
`lane14-evidence/judge_entailment.py`, which was never modified). It parses
the dev fixture papers (`tests/fixtures/papers/`), drafts claims at the
ANALYZE stage with the pinned Flash drafter, pairs each claim with its own
verbatim `support_quote`, and judges a fixed random sample (`seed=42`,
shuffled, blind) with the pinned non-Gemini nemotron judge, the same
`judge.m3b_entailment` call site and the same judge system prompt/schema/escaping.

| Result | Value |
| --- | --- |
| Authoritative pre-repair baseline (Lane 14, sealed, n=40) | **33/40 = 0.825** |
| Lane 20 pilot, original prompt, n=15 (non-compliant, discarded) | 9/15 = 0.600 — draft-stage, not comparable to Lane 14 |
| Lane 20 fresh compliant "before" sample | 51 pairs drafted, **0 judged** — halted at first judge call |
| Lane 20 post-repair entailment rate | **NOT COMPUTABLE** |

**Halt:** the judge returned `HTTP 429 — free-models-per-day`, with
`X-RateLimit-Limit: 50`, `X-RateLimit-Remaining: 0`, reset
`2026-11-28T00:00:00Z` (observed `2026-11-27T08:39:18Z`). Per Ruling 7 the
run stopped immediately: no retry, no model substitution, no paid-tier
escalation. Full incident in `lane20-evidence/HALT-429.json`.

**Interpretation:** 0.825 remains the only valid M3b number for this lane's
baseline. The repair is principled and static checks are green, but its
directional effect is **unmeasured**. The next operator must re-run
`python lane20-evidence/measure.py before` and `… after` after the quota
resets (or with a funded key), confirm ≥40 judgments per arm, and only then
decide whether to merge.

### Known limitations of the harness (disclose on re-run)

* Pairs are taken at **ANALYZE output**, not from committed claims after
  WRITE/JUDGE. This is where the dominant over-specification originates, but
  it is a different population from Lane 14's answer-path citations.
* Fixture passages are capped at 2800 chars; a transient Gemini 504 required
  adding bounded 5xx retries (a real 429 still halts).
* Judge cost per call was ~$0.00035 here, below Lane 14's ~$0.00093.

---

## Spend (shadow, production list prices)

| Ledger | Events | Shadow USD |
| --- | --- | --- |
| `lane20-evidence/draft_costs.jsonl` (`compile.analyze`) | 67 | 0.11753000 |
| `lane20-evidence/judge_costs.jsonl` (`judge.m3b_entailment`) | 16 | 0.01728120 |
| **Total** | **83** | **0.13481120** |

Actual cost: **$0.00**. Judge spend is **$0.0173 against the $0.50 ceiling**.
The draft ledger includes the discarded pilot and the aborted run; both are
retained because the ledger is append-only.

---

## Gate C evidence

Manifest: `lane20-evidence/SHA256SUMS.txt`, generated by the Lane 13 CRLF
procedure (`Path.write_text(..., newline=None)` on Windows) with the Ruling 31
`git ls-files` assertion that every listed path is tracked before writing.

* Manifest SHA-256: `0b5ac76be8ba58c43e663adfb953da35b234a7f95fecd18c113c80aa37a51904`
* 12 files listed; 12 CRLF line endings, 0 bare LF (verified at generation).
* All listed paths git-tracked: asserted by `git ls-files` before writing.
* Frozen diffs: empty (verified above).

---

## Measurement phase — 2026-11-29 — STOP (quota-blocked, gate NOT met)

The harness was re-run after the reported quota reset. **The gate is NOT met and
this lane is NOT complete.** Two fresh draft arms were produced with the drafted
harness (`lane20-evidence/measure.py`): the same 46 fixture passages (seed 1234),
the same pinned non-Gemini nemotron judge, the same SYSTEM/SCHEMA/escaping and
seed 42. Only the ANALYZE prompt differs — Arm A embeds the verbatim pre-fix
prompt at `d362783`; Arm B imports the repaired `ANALYZE_PROMPT` from the lane tip.

| | Arm A (control, pre-fix) | Arm B (treatment, fixed) |
| --- | --- | --- |
| Pairs drafted | 53 | 40 |
| Judgments obtained | **18** (below the 40 minimum) | **0** |
| Entailed / judged | 16 / 18 | 0 / 0 |
| Faithfulness rate | 0.889 — partial, non-compliant | N/A — unmeasured |
| Halt | second consecutive HTTP 429 | first judge call HTTP 429 |

**Why incomplete:** the shared OpenRouter key's `free-models-per-day` limit
(50/day) was already exhausted (`X-RateLimit-Remaining: 0`,
`X-RateLimit-Reset: 1795996800000` = 2026-11-30T00:00:00Z) when judging began.
Every worktree shares this one key; no funded or alternate key is available. The
card's 429 policy was honored on both arms: first 429 → wait 60s → retry once →
second consecutive 429 → STOP. No model substitution, no paid-tier escalation,
and the sealed Lane 14 archive was not used as a development target (Ruling 32C).

**Gate evaluation:** Arm B has no faithfulness rate, so
`Arm B >= 0.90 AND Arm B > Arm A` cannot be evaluated. **Do not merge.** Arm A's
partial 0.889 is itself below 0.90 and is not a valid gate input (n = 18 < 40);
it is reported only for transparency, not as a baseline.

**Next operator:** drafted pairs are checkpointed in `claims_before.json` (53)
and `claims_after.json` (40). After 2026-11-30T00:00:00Z (or with a funded key),
re-run `measure.py before|after` to judge them and apply the gate.

### Harness changes made this phase (deviations, all disclosed)

* `TARGET_PAIRS` 44 → 51 (card preference: judge all drafted pairs when budget
  allows; ≥40 remains the binding minimum).
* Judge calls use `max_retries=1` plus an explicit wait-60s / retry-once /
  STOP-on-second-429 wrapper, replacing the judge client's ~1.5s internal
  backoff, to comply with the card's mandatory 429 policy.
* Drafter calls use `max_retries=1` plus the same wait-60s / retry-once /
  STOP-on-second-429 wrapper.
* Added a 4.5s inter-passage pacing sleep to stay under the Gemini 15-req/min
  free-tier limit (a Gemini per-minute 429 halted the first Arm A attempt).
* `COMPILE_PROMPT_VERSION` remains `compile-v0` (unchanged, per the card).
* No frozen file, `qa/`, `llm/cost.py`, migration, or live DB was touched.

### Spend (shadow, production list prices; append-only ledgers)

| Ledger | Events | Shadow USD |
| --- | --- | --- |
| `draft_costs.jsonl` | 186 | 0.31934450 |
| `judge_costs.jsonl` | 34 | 0.03021060 |
| **Total** | **220** | **0.34955510** |

Actual cost: **$0.00**. Additional spend this phase ≈ $0.213 (well under the
$1.50 soft budget). Both ledgers include the earlier aborted/pilot events because
they are append-only and never rewritten.

### Gate C evidence

Manifest regenerated with `manifest.py` (Lane 13 CRLF procedure; Ruling 31
`git ls-files` assertion that every listed path is git-tracked before writing).
Manifest SHA-256: `2ee8a585d78931865f0ae2908b3d3cfc1d2a79f14944f46f66944a53f6cf8c53`
(17 files, 17 CRLF line endings, 0 bare LF). All listed paths are git-tracked;
frozen diffs are empty.

---

## STOP

Judge calls halted on the second consecutive 429 in Arm A and the first judge
call in Arm B (Ruling 7 / card). Lane is pushed with a clean tree. No merge, no
main push, no live-corpus access, no `COMPILE_PROMPT_VERSION` bump. Merging is a
human action; the gate must be re-run after the quota reset before any merge.

---

## Resumption prepared — 2026-11-29 — NOT STARTED (quota reset pending)

At preparation time the clock was **2026-11-29T14:43Z**, before the binding
quota reset of **2026-11-30T00:00:00Z** (`X-RateLimit-Reset: 1795996800000`).
**No judge call was issued, and no claim was drafted, regenerated or redrafted.**
Arm A remains 18/53 (16 entailed, rate 0.889 — partial, below the 40 minimum);
Arm B remains 0/40. The gate is unchanged and not yet evaluable.

**Prepared artifacts (all within `lane/20-faithfulness`, pushed at `7c6b438`):**

* `lane20-evidence/judge_resume.py` — a **judge-only** harness. It reads the
  frozen checkpoints `claims_before.json` (53 pairs) and `claims_after.json`
  (40 pairs) and never calls the drafting path (`measure.py` is NOT used on
  resumption). It preserves the exact judge model, SYSTEM prompt, JSON schema,
  XML escaping, `judge.m3b_entailment` call site, seed-42 blind order, 4.5 s
  inter-passage pacing, and the wait-60 s / retry-once / STOP-on-second-429
  policy. It is idempotent (skips pairs already judged in `judgments_*.json`),
  so a daily-quota halt can be resumed without wasting calls. The reset
  timestamp is enforced **in code**: a bare run before 2026-11-30T00:00:00Z
  exits without issuing any judge call (verified). `--check` validates state
  with no network call (verified).
* Worktree isolation retained at `..\WikiMind-L20` on `lane/20-faithfulness`;
  only the judge/cost/config/prices modules (unchanged from base) are used, so
  the judge settings are byte-identical to the halted run.

**Scheduled continuation:** three idempotent prompt automations deliver to this
session after the reset — 2026-11-30T00:02:00Z (primary), 2026-12-01T00:02:00Z
(continuation), 2026-12-02T00:02:00Z (safety). The 2-minute buffer avoids a
spurious reset-boundary 429. The arithmetic requires more than one day: 40
Arm-B + 35 remaining Arm-A = **75 judge calls** against the observed 50/day
free-tier cap. The harness stops on the first real 429; a later scheduled run
resumes from checkpoints. If any arm finishes below 40, the shortfall is
reported rather than a rate claimed.

**Deviations:** none in measurement settings. The only new artifact is the
judge-only harness; no frozen document, `qa/`, `llm/cost.py`, migration,
`COMPILE_PROMPT_VERSION`, or live corpus was touched.

**Gate C manifest regenerated for the prepared state:** `a161ae73ff490a915c
ad368a3c86c156f3b695517a5373f1a53e318cb96ef7a0` (18 files, 18 CRLF line
endings, 0 bare LF), produced by `manifest.py` with the Ruling 31 `git ls-files`
assertion that every listed path is git-tracked. The scheduled judging run MUST
regenerate it again once `judgments_*.json` / `RESUME-STATUS.json` are final.

---

## Measurement resumption — 2026-11-30 — STOP (quota-blocked, gate FAILED)

The harness ran from the frozen checkpoints only. `judge_resume.py --check`
confirmed `before_reset: false` at 2026-11-30T15:33:58Z and a present key. No
claim was drafted, regenerated or redrafted; `measure.py` was not used.

| | Arm A (control, pre-fix) | Arm B (treatment, fixed) |
| --- | --- | --- |
| Pairs drafted | 53 | 40 |
| Judgments obtained | **27** (below the 40 minimum) | **40** (complete) |
| Entailed / judged | **21 / 27** | **30 / 40** |
| Faithfulness rate | 0.7778 — partial, non-compliant | **0.750** — complete |
| Failed to complete | 1 (SSL handshake timeout, retried next run) | 0 |
| Halt | second consecutive HTTP 429 | — (all pairs judged) |

**Gate verdict: NOT COMPLETE — honest negative result.** The gate is unchanged
(`Arm B >= 0.90 AND Arm B > Arm A`). Arm B's fully-compliant rate of **30/40 =
0.750** is below 0.90, so the first conjunct fails outright. Arm A is **13
judgments short** of the 40 minimum (21/27, n = 27 < 40), so its rate is not a
valid gate input; the observed direction is B (0.750) < A (0.7778), i.e. **no
improvement is demonstrated**. No `COMPILE_PROMPT_VERSION` bump, no merge, no
main push. (Caveat retained from the harness limitations: these are ANALYZE-stage
pairs, a different population from Lane 14's answer-path citations.)

**Halt:** OpenRouter `free-models-per-day` reached `X-RateLimit-Remaining: 0`
at 2026-11-30T15:53:30Z (`X-RateLimit-Reset: 1796083200000` =
2026-12-01T00:00:00Z). The mandatory policy was honored: first 429 → wait 60 s →
retry once → second consecutive 429 → STOP. No model substitution, no paid-tier
escalation, no extra retries (Ruling 7). The scheduled 2026-12-01T00:02Z and
2026-12-02T00:02Z continuations will resume Arm A's remaining 26 pairs —
including the one transient SSL failure — so both arms can be reported at full
n; this cannot change the Arm B < 0.90 verdict.

**Deviations:** none in measurement settings — same passages, same pinned
non-Gemini judge, same SYSTEM/SCHEMA/escaping/call site, seed 42, 4.5 s pacing.
Operational notes: the first invocation was interrupted by the operator after 7
Arm-B judgments and was resumed idempotently from checkpoints (no pair re-judged);
one non-429 judge call failed with an SSL handshake timeout and was recorded as
`entailed: null`, to be retried. No frozen file, `qa/`, `llm/cost.py`, migration,
or live corpus was touched.

**Spend (shadow, production list prices; actual $0.00):** this resumption added
49 metered judge calls / **$0.04130940** shadow over two invocations. Cumulative
ledgers: `draft_costs.jsonl` 186 events / **$0.31934450**;
`judge_costs.jsonl` 83 events / **$0.07152000**; **total $0.39086450** shadow.

**Gate C manifest regenerated:** `2501c20704947e3e9eeab7607be12323514172ae2722cd5b374a85d23d83a1c8`
(19 files, 19 CRLF line endings, 0 bare LF), produced by `manifest.py` with the
Ruling 31 `git ls-files` assertion that every listed path is git-tracked.

---

## Measurement resumption — 2026-12-01 — COMPLETE, gate FAILED (honest negative)

The quota reset (`X-RateLimit-Reset: 1796083200000` = 2026-12-01T00:00:00Z) was
reached. `judge_resume.py --check` at 2026-12-01T14:49:25Z confirmed
`before_reset: false` and `openrouter_key_present: true`. The judge-only harness
ran from the frozen checkpoints: **no claim was drafted, regenerated or
redrafted, and `measure.py` was not used.** Arm B needed no work (already 40/40);
Arm A's remaining 26 pairs (including the one transient SSL failure) were judged
in this run. No halt occurred and no 429 was returned.

| | Arm A (control, pre-fix) | Arm B (treatment, fixed) |
| --- | --- | --- |
| Pairs drafted | 53 | 40 |
| Judgments obtained | **53 / 53** | **40 / 40** |
| Entailed / judged | **39 / 53** | **30 / 40** |
| Faithfulness rate | **39/53 = 0.7358** | **30/40 = 0.7500** |
| Failed to complete | 0 (one stale `null` record retained append-only; its pair was subsequently judged) | 0 |

**Gate verdict: FAIL — honest negative result.** Gate unchanged
(`Arm B >= 0.90 AND Arm B > Arm A`). Arm B's full-sample rate of **30/40 =
0.750** is below 0.90, so the first conjunct fails outright. Arm B does exceed
Arm A (**0.750 > 0.7358**), but that directional result cannot satisfy the gate.
Both arms now meet the 40-judgment minimum, so the gate is fully evaluable and is
recorded as **FAIL**. No `COMPILE_PROMPT_VERSION` bump, no merge, no main push.
(Caveat retained: these are ANALYZE-stage pairs, a different population from
Lane 14's answer-path citations.)

**Deviation note (reporting only):** `RESUME-STATUS.json` reports
`failed_to_complete: 1` for Arm A because the earlier SSL-failure detail
(`entailed: null`) is retained in the append-only checkpoint. That same pair was
re-judged successfully in this run, so all 53 unique pairs now have exactly one
valid judgment (verified: 53 unique valid pair keys, no duplicates, no unjudged
pairs). The count is a stale append-only artifact, not a shortfall.

**Spend (shadow, production list prices; actual $0.00):** this invocation added
**26** metered judge calls / **$0.02644080** shadow. Cumulative ledgers:
`draft_costs.jsonl` 186 events / **$0.31934450**; `judge_costs.jsonl` 109 events /
**$0.09796080**; **total $0.41730530** shadow.

**Gate C manifest regenerated:** `c9a1b114e8922569371ef8247d57646456eb32b9763b5da3c3f12e55d6f4b0b8`
(19 files, 19 CRLF line endings, 0 bare LF), produced by `manifest.py` with the
Ruling 31 `git ls-files` assertion that every listed path is git-tracked.
