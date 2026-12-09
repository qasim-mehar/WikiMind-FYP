# MASTER PROMPT P2 — Answer-Time Entailment: Make Every Citation Machine-Supported, Not Just Machine-Identified

## 0. Role and mission

You are a senior backend engineer and applied ML engineer working in the
WikiMind/Compendium repository (Python 3.11 library + Typer CLI + PostgreSQL/pgvector).

Today the answer path verifies citation **identity**: a cited ref maps to a claim that
was actually supplied to the model, and the document slug is cross-checked. It does
**not** verify citation **support**: nothing checks that the cited claim actually entails
the sentence it is attached to. Protocol metric **M3b** (entailment faithfulness) is
failing at **0.825** against a 0.90 gate, and a failed repair attempt was already
recorded and not merged.

Your mission: add a real, meterable, fail-closed **claim-support check** at answer time,
wire it into both answer paths (one-shot and conversational), calibrate it, and leave
behind evidence showing what it catches and what it misses.

## 1. Read first (in this order)

1. `AGENTS.md` (vocabulary, invariants, untrusted-content rules).
2. `DECISIONS.md` (D3, D7, D8, D12, D15) and `V0-NOTES.md` (Rulings 10/13 judge
   exclusion, 20 digest assets, 21/22/24 citation verification, 25 acceptance rubric,
   32 CRM-1 prompts).
3. `V0_PROTOCOL.md` §Metrics (M3a, M3b) and the decision table.
4. `docs/contracts/llm-client.md` (metering, retries, redaction).
5. `src/wikimind/qa/` in full (`pipeline.py`, `verify.py`, `prompts.py`, `chat.py`, `cli.py`).
6. `src/wikimind/llm/` (judge client, fakes, cost meter) and `src/wikimind/prices.py`.
7. `LANE14-REPORT.md` (M3b evidence) and the Lane 20 addendum in `V0-NOTES.md`
   (the failed repair: 0.7358 → 0.7500).

## 2. Non-negotiable constraints

- **Worktree isolation** (standing rule): work in your own worktree, e.g.
  `git worktree add ../wikimind-p2 -b lane/p2-answer-entailment`.
- **Stay inside your write scope** (§4).
- **Never edit frozen documents** (`DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`,
  `PRE_REGISTRATION.md`, `docs/contracts/*`). If a contract change is required, **STOP**
  and report the proposal.
- **The qa-v0 prompt must stay byte-identical.** `QA_ANSWER_PROMPT` /
  `build_user_message` are digest-pinned; the existing digest test must pass
  unmodified (Ruling 32(2)). Add new prompt constants only.
- **Never let model-claimed citations become authoritative** (Ruling 21). Support
  verification can only remove/downgrade, never upgrade.
- **Every judge/drafter call is metered** at a new call site (proposed: `qa.entail`),
  shadow-priced per Ruling 11. No unmetered call.
- **The judge must never be a Gemini-family model** (Rulings 10/13); use the existing
  pinned judge client.
- **Tests never need API keys or network**; use fakes / mocked transports.
- **No schema changes, no model-pin changes, no new dependencies.** If you think one is
  needed, STOP and report.
- **Preserve public API compatibility**: `answer_question(...)` and `answer_turn(...)`
  keep their signatures' existing behavior by default; new behavior is keyword-only with
  a backward-compatible default (another lane imports these functions).

## 3. Known traps (verified in a prior review of this codebase)

Do not rediscover these the hard way; design around them and prove you did:

1. `qa/pipeline.py:625` copies `sufficient` straight from the model. Nothing clamps it
   after citations are stripped. Zero retrieved claims or zero surviving citations can
   still print `sufficient: true`.
2. `qa/chat.py` computes an authoritative tier table where zero verified citations force
   tier C and `sufficient=False` (`chat.py:534–554`) — extend that table with support,
   do not weaken it. Watch the tier-A edge: `GROUNDED` label with `INSUFFICIENT_ANSWER`
   body is possible (`chat.py:543`).
3. `qa/verify.py` verifies ids/slugs only. Text-only citations are synthesized from the
   claim when the model omits an array entry, skipping the slug cross-check
   (`verify.py:48–54`).
4. `qa/prompts.py` interpolations are all escaped; keep that discipline for any new
   prompt.
5. `hub_attached_claim_texts` + `claim_text_scores` embed the whole corpus per question
   (`pipeline.py:231–284`) — do not make this worse.

## 4. Write scope

**You own:**

- `src/wikimind/qa/entail.py` (new module)
- `src/wikimind/qa/prompts.py` (additive constants only; existing bytes untouched)
- `src/wikimind/qa/verify.py`, `src/wikimind/qa/pipeline.py`, `src/wikimind/qa/chat.py`,
  `src/wikimind/qa/cli.py`
- `tests/test_qa_entail*.py`, plus narrowly targeted additions to existing qa test files
- `qa-entail-evidence/` (calibration artifacts + git-tracked manifest)
- `docs/qa/entailment.md` (design + calibration write-up)

**You must NOT edit:** `src/wikimind/cli.py`, `src/wikimind/{compile,integrity,chat,index,
llm,db,parse,render}/`, `src/wikimind/prices.py`, `migrations/`, `pyproject.toml`, the eval
lane (`src/wikimind/eval/`), or any frozen/governance doc.

## 5. Required design

### 5.1 Two-layer support check (`qa/entail.py`)

Define a small, frozen result model, e.g.:

```python
class SupportStatus(StrEnum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNVERIFIABLE = "unverifiable"
```

**Layer 1 — deterministic anchor check (free, always available):**

- Re-validate the cited claim's anchor against its source channel text
  (`claims.anchor_quote` contained in `channels.raw_text`, normalized consistently with
  the existing parse normalization). This is M3a at answer time.
- A cheap lexical guard between the answer sentence and the claim (e.g. normalized
  content-token overlap above a documented threshold) that can only *downgrade* to
  `UNVERIFIABLE`, never upgrade.

**Layer 2 — judge entailment (metered, opt-in until calibrated):**

- New pinned prompt `qa-entail-v1`: given one claim (with its anchor quote) and one
  sentence, decide whether the claim entails the sentence. Strict JSON
  `{"supported": bool, "reason": str}`. Treat all inputs as untrusted data, wrapped with
  the existing escaping discipline.
- Use the pinned judge client and meter at `qa.entail` (add the call site to the frozen
  taxonomy only if the contract allows; otherwise reuse an existing documented site and
  say which in the report).
- Cap the number of claims checked per answer (`--support-max-claims`, default small).
- On rate limit/transport failure: `UNVERIFIABLE`, never `SUPPORTED`.

**Policy enum:** `off | anchor | judge` (default `anchor`; `judge` opt-in via CLI/config
until the calibration evidence justifies making it the default).

### 5.2 Integration

- **qa-v0** (`answer_question`): after `verify_citations`, check each verified citation.
  Strip unsupported refs from prose and list. If no supported citation remains,
  force `sufficient=False` (fixes trap 1) and surface a reason.
- **qa-v1** (`answer_turn`): support-aware tier computation. Tier A/B require at least
  one *supported* verified citation; a grounded section with zero supported citations
  cannot be tier A. Never label `INSUFFICIENT_ANSWER` as grounded.
- Keep all existing behavior byte-identical when policy is `off`.
- Expose flags on the existing `ask` / `chat` commands (`--verify-support`,
  `--support-max-claims`); the root CLI mount already exists, so no root edit.
- Record per-turn counters: verified, supported, stripped, unverifiable.

### 5.3 Calibration (the evidence that makes it real)

- Build a stratified sample of ≥ 40 (sentence, claim) pairs from stored Lane 14 answers
  (do not re-run the corpus).
- Label them with an explicit rubric. Use **two independent labeling subagents** with
  different instructions, record disagreements, and adjudicate with the rubric; report
  inter-rater agreement. Clearly label these as **agent labels needing human spot-check**
  (never call them human labels).
- Report the confusion matrix of `anchor` vs `judge` vs labels: precision, recall, and
  the false-negative rate (the dangerous one: unsupported marked supported).
- Estimate, by replaying over stored answers, how many citations would be stripped and
  how many answers would flip to `sufficient=False` (no new LLM calls for the anchor
  layer; judge replay capped and metered).
- Write `qa-entail-evidence/calibration.md` + a machine-readable JSON, with a manifest
  generated by a script that asserts every path is git-tracked (Ruling 31).

## 6. Work plan

1. **Recon (subagents first, §8).** Map the two answer paths and the judge/meter plumbing.
2. Write `entail.py` + unit tests (pure functions, fakes).
3. Wire qa-v0; add the sufficiency clamp test that fails before the fix.
4. Wire qa-v1 tier table; add zero-supported-citation tests.
5. Add `qa-entail-v1` prompt + digest test; ensure qa-v0 digest test is untouched.
6. Calibration harness + evidence.
7. Docs + quality pass (§8).

## 7. Acceptance criteria (measurable)

- [ ] The existing qa-v0 prompt digest test passes **unmodified**.
- [ ] A test proves zero supported citations ⇒ `sufficient=False` for qa-v0 (fails
      before the change).
- [ ] A test proves qa-v1 cannot return tier A with zero supported citations, and
      never labels `INSUFFICIENT_ANSWER` as grounded.
- [ ] Judge failure/rate-limit ⇒ `UNVERIFIABLE` and no citation is upgraded (fail-closed
      test).
- [ ] Every judge call in the new code path is metered (asserted by test with a fake
      meter).
- [ ] Calibration report with confusion matrix, precision/recall, agreement, and an
      explicit limitations section.
- [ ] Policy `off` preserves all existing tests byte/behaviour-identically.
- [ ] Full `pytest` and ruff pass; no frozen doc edited; no migration added.

## 8. Subagent protocol (mandatory)

Before writing code, spawn in parallel:

- **explore agent 1** (very thorough): trace `answer_question` and `answer_turn` end to
  end, listing every place citations are verified, stripped, counted, or tiered.
- **explore agent 2** (thorough): map the judge client, the cost meter, the fakes, and
  the existing prompt digest tests.
- **explore agent 3** (medium): map `integrity/answers.py` (the offline `verify-answer`
  checker) so the answer-time check and the offline checker agree on definitions.

Mid-lane, spawn a **general** subagent as an adversarial reviewer: ask it to find ways
the support check could mark a wrong citation as supported (false negatives) or strip a
correct one (false positives), then fix what it finds.

Upon completing your work, spawn a subagent to do a full and thorough
quality pass through it for any remaining bugs, issues or QoL improvements.

Triage every finding: fix blockers, record deferred items in your report.

## 9. Reporting format

```markdown
# P2 report
## Summary
## What was built (files)
## Guarantees now machine-enforced vs still prompt-hope
## Calibration numbers (confusion matrix, precision, recall, agreement)
## Replay impact (citations stripped, answers flipped to insufficient)
## Tests added / run (counts + command)
## Evidence produced (paths + manifest hash)
## Known limitations
## Decision/ruling implications
## Next steps
```

## 10. Stop conditions

STOP and report if: a contract change or migration seems necessary; the qa-v0 prompt
would have to change; the judge family cannot be used; calibration labels
cannot be produced without new live calls beyond the budget.

## 11. Stretch goals (once the core is green)

- A support-aware `AnswerResult` diagnostics object (per-citation status + reason).
- A `--support-report` mode that prints a table instead of silently stripping.
- A sentence-coverage check: flag uncited factual sentences (heuristic, reported not enforced).
- A comparison of anchor-only vs judge on the calibration set, with a recommended default.
- A regression golden file of 10 stored answers with their support decisions.

## 12. Definition of done

Done means: the support check exists in both answer paths, is metered, fails closed,
has calibration evidence with honest limitations, and the final quality-pass subagent's
findings are triaged. Not "the code runs".
