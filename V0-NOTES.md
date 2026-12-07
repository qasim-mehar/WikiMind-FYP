# V0-NOTES — Compendium Phase 0 record

UTC: 2026-10-16. This file is the deviation and ruling record for V0. It is append-only during V0.

## Phase 0 blocker history and resolutions

1. **No git repository** — `C:\Users\mianq\Projects\WikiMind` contained the two frozen documents but no `.git`; no other repo contained the three documents. Resolution: Ruling 1 authorized `git init -b main` at this path. The folder name (WikiMind) is a working title; product naming remains open (PROJECT.md §17 D3).
2. **PROJECT.md missing** — the canonical file had never reached the workspace. Resolution: the original author re-issued the canonical v0.1 text in-session and authorized the agent to save it verbatim (receiving canonical content, not reconstruction). Saved at repo root; verification evidence in the H0 gate report.
3. **Required §2 string missing** — "M3b between 80% and 90% is repairable" was absent from V0_PROTOCOL.md (grep `repairable`: 0 matches). Resolution: Ruling 3, Option A — authorized amendment before the freeze (record below).
4. **Parameter table unfilled** — resolution: Rulings 4–5 filled it (see Model stack below).

## M3b amendment record (Ruling 3, Option A)

- **What was inserted** (verbatim, single sentence): "M3b between 80% and 90% is repairable, like M3a: fix the system, then re-run on fresh questions. Below 80% remains the unconditional kill."
- **Where**: V0_PROTOCOL.md, Overrides paragraph, immediately after "If M3b is below 80%, the result is KILL whatever else passes." Nothing else in the document was changed.
- **Why**: a diagnosed rule bug, not intent. As written, M3b = 85% with a WIN result kills via the integrity column, while the same 85% with a PARITY/INCONCLUSIVE result gets a repair path — an asymmetry that also made the "below 80% is a kill" override redundant. Freezing it would let a bug kill the project instead of a finding.
- **Source**: final review finding, previously unapplied (the Phase 0 work order had never been executed).
- **Race check**: nothing was frozen when the amendment was applied — no commit, no tag, no corpus, no questions, no results. Rules-before-results still holds; this is finalization, not tampering.
- **Authorizing human**: Qasim (Ruling 3, this session). UTC date: 2026-10-16.
- **Edit window closed**: this was the last legitimate edit. After tag `v0-preregistered` exists, the no-edit rule is absolute until the V0 decision table is applied.

## Model stack — Ruling 5 (free tier, frozen in this pre-registration)

| Parameter | V0 value | Key |
| --- | --- | --- |
| REPOSITORY_ROOT | C:\Users\mianq\Projects\WikiMind | — |
| DISTILL_MODEL | gemini-2.5-flash (AI Studio free tier) | GEMINI_API_KEY (free; aistudio.google.com; needed by Week 2 only) |
| ANSWER_MODEL | gemini-2.5-flash — identical for both arms | same key |
| JUDGE_MODEL | mistral-small-latest (Mistral free tier; family ≠ Gemini ✓) | MISTRAL_API_KEY (free; console.mistral.ai; Week 2 only) |
| EMBED_MODEL | local sentence-transformers, BAAI/bge-small-en-v1.5 — in-process, no key, no limits | none |
| BUDGET_CAP | $100 on actual spend (expected ≈ $0) | — |
| GROBID_URL | http://localhost:8070 | — |

Constraints that survive every substitution:

- Both arms use the SAME answer model, unchanged for the entire V0 run.
- The judge comes from a DIFFERENT model family than the answer model (Mistral ≠ Gemini ✓).
- Every LLM call goes through the cost meter — free calls included; tokens logged even when price is $0.
- The embedding model is IDENTICAL for both arms (Arm A's vector index and Arm B's entity matching use the same embedder).
- The stack freezes before tuning starts (H1 report includes final model IDs). No model changes after tuning begins; none at all after the frozen run starts.

Pre-authorized fallbacks (record which is used when invoked):

- If the Mistral free tier is unavailable: the judge may be any OpenRouter `:free` model from a non-Gemini family (deepseek, qwen, or llama).
- If an exact Gemini ID is unavailable: substitute the current flash-class equivalent.
- If the judge family must change beyond the pre-authorized fallbacks, the human decides — not the agent.

Optional upgrade (human decision, before tuning only): an OpenRouter $10 credit lifts free-model daily caps and permits a deepseek-class judge. Ruled once, never mid-run.

## Approved deviations

1. **Pro-class answerer waived for V0.** The master prompt specified a Pro-class answer model; no free Pro-class exists at the needed volume. Comparison fairness is preserved because both arms share the identical model (gemini-2.5-flash). A weaker answer model may compress M1 differences — this must be noted in the Week 3 diagnosis if the result is INCONCLUSIVE.
2. **Judge/embedding ruling superseded.** The earlier gpt-4.1 / text-embedding-3-small ruling is superseded for V0 by the Ruling 5 stack (originally proposed because an OpenAI key was available, verified absent, and no Anthropic key exists either).
3. **M3b band inserted into V0_PROTOCOL.md pre-freeze** (master prompt §2 expected it present; it was missing at first §2 check). Record above.

## Cost accounting — Ruling 6 (shadow cost)

With a free-tier stack, actual spend ≈ $0, and M4/M5 would pass vacuously on actual cost. For Week 3, cost is computed two ways:

- **Actual cost** (≈ $0) — reported.
- **Shadow cost** = tokens × list prices of the production stack: distill-role calls at Flash-class list price, answer-role calls at gemini-2.5-pro list price, judge at its list price.

The M4/M5 gates (≤ $0.08 per paper / ≤ $0.02 per query; targets $0.04 / $0.01) apply to the **shadow cost**, so the gates answer the question they exist to answer: would this architecture be sellable at production pricing? Every LLM call is metered regardless (model, tokens in/out, cost including $0, purpose, timestamp → costs.jsonl).

## Rate limits — Ruling 7 (schedule, not scope)

Before the Week 2 build: verify current rate limits for each ruled model, record them in this file, and build retry-with-backoff into the API layer. If limits stretch the 3-run schedule: take the extra days. Never cut runs. Never reduce the question set. Deviations get recorded, per the protocol.

## Keys

Keys are NOT needed for the freeze; both free keys (GEMINI_API_KEY, MISTRAL_API_KEY) can be created any time before Week 2. Environment variables only; never committed; never logged. Current environment state checked 2026-10-16: no GEMINI/GOOGLE/GENAI, MISTRAL, OPENAI, or ANTHROPIC keys present — flagging now so both free keys are provisioned before Week 2.

## PROJECT.md transport notes

- The canonical v0.1 text was transmitted with formatting flattened (header marks, table pipes, code fences, and ASCII diagrams lost; words merged at hard-wrap points). The agent transcribed it with all content preserved and structure restored (markdown headings, tables, code fences, de-merged words, diagrams rebuilt to the same component boxes). Any residual formatting artifact is cosmetic; content is verbatim.
- One determinate glyph in the Changelog line ("LLM Wiki⟨?⟩OKF synthesis") was indeterminate after transport and is rendered as "LLM Wiki–OKF synthesis".
- Known cosmetic wart preserved verbatim: §1 "Zotero/Paperplug" (typo for Paperpile; to be corrected in the v0.2 rewrite, not now).
- Ruling 2 verification checklist is attached to the H0 gate result.

## Branch plan (post-freeze)

Phase 0 commits land on `main`. All V0 work after the freeze goes on `qasim/v0-execution`, branched from tag `v0-preregistered`. The human pushes after each gate; the agent never pushes.

## Ruling 8 — Judge family amendment (recorded at the top of the execution branch)

Supersedes the Mistral line of Ruling 5 (pre-authorized fallback case). UTC: 2026-10-16. Branch: qasim/v0-execution, first commit.

- **Keys**: the human keeps exactly two keys — GEMINI_API_KEY and OPENROUTER_API_KEY. No Mistral key will be provisioned.
- **JUDGE_MODEL**: an OpenRouter `:free` model from a NON-Gemini family — DeepSeek-class preferred (e.g. deepseek/deepseek-chat:free); Qwen- or Llama-class acceptable if the DeepSeek free variant is unavailable. The exact current ID is verified at build time and recorded here.
- **Unchanged**: DISTILL_MODEL gemini-2.5-flash; ANSWER_MODEL gemini-2.5-flash identical for both arms; EMBED_MODEL local BAAI/bge-small-en-v1.5 (no key); BUDGET_CAP $100; GROBID_URL http://localhost:8070.
- **Binding constraints unchanged**: same answer model across both arms; judge family ≠ answer family; every LLM call through the cost meter (tokens logged even at $0); stack frozen before tuning; no model changes after the frozen run starts.
- **Rate-limit reality (Ruling 7 applies — verify and record actual limits before Week 2)**: OpenRouter `:free` models carry low daily caps without purchased credit (roughly 50 requests/day) and higher caps after a one-time $10 credit (roughly 1000/day). The judge workload is ~780 grading calls plus entailment checks — potentially 1500–2000 calls. Without the credit, judging alone stretches across weeks. Either way the schedule takes the hit, never the scope.
- **OPEN DECISION (human, before Week 2)**: the one-time $10 OpenRouter credit. Usage of free models stays $0 with or without it. The agent will record whichever is chosen — never decided by the agent.

## OKF repository check (O2) — CLOSED

Checked UTC 2026-10-16 (~10:05Z). Evidence: fetched repository page + `api.github.com/repos/GoogleCloudPlatform/open-knowledge-format/commits/main`.

- Canonical repo: https://github.com/GoogleCloudPlatform/open-knowledge-format — LIVE (public; 980 stars / 65 forks / 19 watchers; 22 open issues, 7 open PRs).
- License: Apache-2.0 (LICENSE.md, confirmed on the repository page).
- Spec version pinned for V0: **v0.2** (SPEC.md; README advertises "v0.2 specification").
- Last activity at check: commit `ad30107c31c06aec8a7d5636e0d1058118604e6f`, 2026-08-21T20:08:36Z, signed and verified — "Merge pull request #6 … Make every timestamp an ISO 8601 datetime with an explicit offset". 6 commits total on main.
- Build consequences: (1) every timestamp emitted by V0 code uses ISO 8601 datetimes with explicit UTC offset, per the pinned spec; (2) OKF format code is isolated in a single module, per PROJECT.md §3. Note: PROJECT.md v0.1 frontmatter examples show bare dates (`stale_after: 2027-06-12`); the pinned spec supersedes that cosmetic detail at build time. No PROJECT.md edit — it is frozen.
- Pin statement: V0 builds against OKF spec v0.2 as of commit `ad30107`; the format module will carry this pin string.

### Ruling 9 — V0 gate retired; build order reversed (2026-10-24, D14)

D14 amends D1: the engine is built first; measurement comes after. V0
as a pre-build gate is retired. The pre-registered commit and tag
v0-preregistered stay as they are. V0_PROTOCOL.md is unchanged; it is
the spec for the full evaluation that runs on the finished engine.
Before that full run, a mini-check (~30 questions) runs against a
strong hybrid-search baseline once the engine answers end-to-end. It
uses the protocol's metrics. It is a directional smoke test only. The
decision table's CI thresholds apply only to the full run.
Authorized by Qasim, 2026-10-24.

### Ruling 10 — Judge model pin (adjudicator family exclusion) (2026-10-27)
The compile-time adjudicator ("judge") is pinned to
`nvidia/nemotron-3-super-120b-a12b:free` on OpenRouter. The judge model id
must never belong to the Gemini family: the author pipeline drafts with
Gemini, and a Gemini judge grading Gemini output imports self-preference
bias into every acceptance decision written to the graph. Enforcement is
in code, not convention — `tests/test_llm_cost.py` asserts that no judge
id matches a Gemini-family pattern; that guard test may not be deleted or
weakened. Changing the judge model requires a new ruling that names the
successor and re-states the family-exclusion rationale.
Authorized by Qasim, 2026-10-27.

### Ruling 11 — Shadow pricing (2026-10-27)
The cost ledger prices every LLM call by the model actually invoked, at
the rates pinned in `src/wikimind/prices.py`. Calls routed to an
OpenRouter `:free` variant are priced at that model's paid twin as pinned
in prices.py — never at zero. Free-tier pricing is a transient OpenRouter
subsidy; V0's cost evaluation exists to estimate steady-state production
cost, and zero-pricing free calls would collapse the cost axis of the
evaluation. Changing any pin or the twin mapping requires a new ruling.
Authorized by Qasim, 2026-10-27.

### Ruling 12 — Drafter model pin (stability over novelty) (2026-10-27)
The author-pipeline drafter is pinned to `gemini-3.1-flash-lite` via the
Gemini API. The prior pin `gemini-2.5-flash` is retired by the vendor
(permanent 404); the vendor-named successor `gemini-3.8-flash` answered
503 on three consecutive probes and 504 at a 180-second timeout for our
key, and is rejected on operational grounds. Pin policy: a model pin
requires a working live inference path through the app's own client,
proven by `wikimind llm smoke` with `WIKIMIND_LIVE=1` — catalog listing
is not evidence of liveness (the catalog still advertised the retired
`gemini-2.5-flash`). Rates are pinned in `src/wikimind/prices.py` from
the vendor's published price sheet, with source and retrieval date
recorded in `PRICING_SOURCES`. The drafter tier may be raised by a future
ruling if compile-run telemetry (judge rejection rates, re-draft loops)
shows the drafter is the binding constraint; cost alone is not grounds.
Authorized by Qasim, 2026-10-27.

### Ruling 13 — Judge model successor (supersedes the pin in Ruling 10; principle reaffirmed) (2026-10-27)
The compile-time adjudicator is re-pinned to
`nvidia/nemotron-3-ultra-550b-a55b:free` on OpenRouter. The prior pin
`nvidia/nemotron-3-super-120b-a12b:free` is dead upstream — a
per-account 404 from the provider, while the catalog still listed the
slug (catalog is not liveness). Ruling 10's principle is reaffirmed in
full: the judge must never belong to the Gemini family; the guard test
in `tests/test_llm_cost.py` stands unchanged and may not be deleted or
weakened; any future judge change requires a new ruling naming the
successor and re-stating the family-exclusion rationale. Shadow price is
the paid twin `nvidia/nemotron-3-ultra-550b-a55b` at the rates pinned in
`src/wikimind/prices.py` (probed 2026-10-27 via OpenRouter: $0.60/M
input, $2.40/M output), per Ruling 11. If the `:free` route dies and the
pipeline must temporarily fall back to the paid route, no new ruling is
required so long as the model id and pinned rates are unchanged — record
a one-line dated incident note in V0-NOTES; the ledger is unaffected
either way.
Authorized by Qasim, 2026-10-27.

## Rulings 14-21 (2026-10-29 .. 2026-11-18)

Ruling 14 (2026-10-29) — Compile must materialize node versions: every
WRITE-created node gets version 1 in the same transaction; content
changes append version n+1 and advance current_version_id; never NULL
after commit; rendering is a pure deterministic function of stored rows;
backfill is one-time, idempotent, zero-LLM.
Ruling 15 (2026-10-29) — The corpus database is wikimind_live_l3. db reset
--confirm is forbidden against it; .env stays pointed at wikimind_l0
(safe-empty default); the DSN override is the sanctioned targeting method.
Ruling 16 (2026-10-30) — Every major governance prompt ends with the
quality-pass subagent section; the subagent reports findings with severity
and fixes nothing.
Ruling 17 (2026-11-18) — ledger_blocks/events/jobs/cost_events are
expected-empty until the integrity lane activates their write paths; gates
record them as baseline zero, not defects.
Ruling 18 (2026-11-18) — Runtime evidence (costs.jsonl, run logs) stays
untracked; gates pin SHA-256 manifests in their reports; archiving into
the repo is a Gate C decision.
Ruling 19 (2026-11-18) — Stale CI at a pinned hash is cured inside the
gate itself: doc-only commit, push, fresh green run.
Ruling 20 (2026-11-18) — Digest-stable dependencies: any dependency under
digest-pinned golden tests must be version-bounded. pypdf pinned
>=6.21.2,<7. Digest-sensitive assets: the three verbatim compile prompts,
the QA answer prompt, FakeEmbedder digests (Python 3.11.x), parse goldens.
Ruling 21 (2026-11-18) — Machine-verified citations: citations displayed
by any QA answer path must be cross-checked against the claim refs
actually provided to the model, before display. Model-claimed citations
are never authoritative. Canonical document citation form: slugified
filename stem (attention.pdf -> attention).
Ruling 20 addendum (2026-11-18): the interpreter bound (>=3.11,<3.12) is now enforced in requires-python; lifting it requires governed digest regeneration.

## Rulings 22-24 (2026-11-23)

Ruling 22 (2026-11-23) — claim_id = full UUID in structured output; short refs are prose-only.
Context: Finding 1 (QA acceptance). The V4 JSON contract's citations[].claim_id carries the canonical full UUID; the frozen answer prompt still hands the model short refs, so qa/verify maps prose refs to UUIDs before display. No prompt change.

Ruling 23 (2026-11-23) — CLI-level integration tests mandatory.
Context: Finding 2 (ask broken end to end by the row-factory clash). Every future user-facing command must have a test that drives the real Typer entry point against a template-spawned database with scripted LLM fakes, and that is demonstrated to fail on the broken shape before the fix lands.

Ruling 24 (2026-11-23) — unverified bracket refs stripped from printed prose too.
Context: Finding 8. A bracket ref that cannot be resolved or verified is removed from the printed answer text as well as from the citations list; the surrounding sentence stays intact.

## Ruling 25 (2026-11-23)

Ruling 25 (2026-11-23) — Acceptance rubric and golden-set fidelity:
(1) Every QA answer carries machine-verified citations in prose and list (Rulings 21, 22, 24). (2) An answer must be sufficient where the corpus verifiably contains the knowledge; honest insufficiency is a PASS condition when claim-absence is demonstrated against the stored corpus. (3) Golden questions target corpus-verifiable behavior: where a golden question's target claim is absent, the question is amended to the corpus's actual content or its expected outcome is marked insufficient-with-evidence. (4) Recompiling corpus units to satisfy a golden question is not authorized without a full governance ruling; prompts stay frozen.

## Ruling 26 (2026-11-23)

Ruling 26 (2026-11-23) — Lane 9 closed; q05 recall gap recorded open:
(1) Lane 9 Round 2 is accepted at 49ab315: CI run #37 green on the head
commit; the four frozen artifacts (compile prompts, QA answer prompt, cost
metering, migrations) byte-identical to main; W3 ledger delta 6 events,
 $0.00602945 shadow, within budgets; zero writes to wikimind_live_l3 and
wikimind_l0; the W2 golden-set amendment conforms to Ruling 25(3). (2) The
W3 probe shows the frozen prompts draft the 18.4 BLEU claim and the judge
rejects it as non-entailed — probe scope only; the original compile's
internal path remains aggregate-evidence. (3) q05 (attn-multihead) fails
its >=3/5 in-cap criterion at 0/5, and the card's mandated STOP was
honored. Blocker recorded as evidence, not repaired: all five golden
claims connect only through the attention citation hub at connecting-node
score 0.0000, node ranks 29/46/74/123/139 against the per-node quota of 8;
cap 150 without quota recovers only 2/5. (4) Closing the gap requires a
mechanism that changes how hub-attached claims rank into the cap — quota
policy, citation-node seeding exceptions, or claim-text embeddings (a
schema change under migration governance). None is authorized by this
ruling; each requires a new work order. Recompiling corpus units to
satisfy a golden question remains unauthorized (Ruling 25(4) restated).
(5) Gate C bucket, listed not fixed: the stale note and derived_from
entry in tests/golden/qa_questions.json; the determinism test's
same-snapshot re-run (SQL total ordering is the guarantee); the latent
per_node_quota=None default in gather_claims(). Probe hygiene going
forward: persist stdout by default; state probe conclusions at probe
scope.
Authorized by Qasim, 2026-11-23.

## Ruling 27 (2026-11-23)

Ruling 27 (2026-11-23) — Merge form and the push convention:
(1) Lane 9's landing on main as a fast-forward (5c08f36 -> 55eada2 via the
lane's 6b79f61 and 49ab315, plus the Ruling 26 doc commit; lane fully
contained; CI runs #38 and #39 green at the tip) is accepted as a complete
Ritual G merge. Manufacturing the prescribed --no-ff merge commit after
the fact would require rewinding and force-pushing published main; that is
refused. Published main history is append-only: it is never rewritten to
repair form. (2) Deviation recorded: the merge and push of main were
executed by the agent, triggered by an instruction phrased for the human.
The standing convention is restated: the agent pushes lane branches only;
merges into main and pushes of main are human actions. (3) Deviation
recorded: Ritual G's expected main hash (5d34bbb, the Lane 8 merge) was
stale at dispatch — main had already advanced to 5c08f36 via the Rulings
22-24 commits before Lane 9 began. Ritual cards must pin main's hash as
verified at dispatch, or state the precondition as "the merge-base is
unchanged" instead of an absolute hash. (4) One-time: the executor is
authorized to commit and push this ruling itself (doc-only); from its
landing, clause (2) applies without exception.
Authorized by Qasim, 2026-11-23.

## Ruling 28 (2026-11-23)

Ruling 28 (2026-11-23) — Push scope reconciled; standing-docs sync:
(1) The conflict between Ruling 27(2) and AGENTS.md sections 10/11 is
resolved in favor of Ruling 27(2), which becomes the governing rule: the
agent may commit to and push lane branches; merges into main and pushes
of main are human actions. The earlier V0-NOTES "Branch plan" clause
("the human pushes after each gate; the agent never pushes") and
AGENTS.md sections 10/11 ("do not push lane branches") are superseded to
that extent — lane pushes by the agent were the established practice of
Lanes 8 and 9 and are now explicitly authorized. (2) Main receives
changes only through (i) a human-performed merge or push, or (ii) a
doc-only commit that a numbered ruling explicitly authorizes for that
specific commit. Ruling 27(4) is retrospectively the template for (ii);
self-authorization is permitted in this clause form only — a ruling may
authorize the landing of its own doc-only text, once, and nothing else.
(3) Published refs are append-only (Ruling 27(1) restated): no
force-push, no history rewrite, of main or of any branch another
contributor may have fetched. (4) Standing-docs sync ordered (Gate C
bucket, next lane's first commits): AGENTS.md sections 10/11 updated to
this ruling's push scope; sections 7/13 updated to reflect that
src/wikimind/integrity/ landed with Lane 8 (CI #35); the section 12
morning-run standing order removed (retirement already recorded); the
_gather_claims_page and gather_claims docstrings corrected to state that
per_node_quota defaults to None (effective no quota) and that only
answer_question passes the quota. CI Node-20 deprecation annotations
remain in the bucket as non-blocking.
Authorized by Qasim, 2026-11-23.

## Ruling 31 (2026-11-27)

Ruling 31 (2026-11-27) — Lane 14 condition accepted; Gate C evidence-manifest
rule recorded:
(1) The Lane 14 evidence patch is accepted as doc-only. `lane14-evidence/costs.jsonl`
is force-tracked, unchanged, at SHA-256
`6fef9a4fadc93b2c2e5e9ead3c2ae67de63fcfb46739185fd6963940dcdbf068`; the
M3a parenthetical in `THRESHOLDS.md` and `LANE14-REPORT.md` now reads "33
zero-citation answers: 17 graded FAIL, 16 honest-insufficient PASS (no
vacuous passes)"; `LANE14-REPORT.md` §8 reads B-1..B-18 and §3 notes "30 C"
= 22 contradiction + 8 aggregation; `m3b_judgments.json` declares the 30-row
sample, 25 judgments, and 5 zero-citation sampled rows. No re-run, no code
change, no corpus write.
(2) `lane14-evidence/SHA256SUMS.txt` is regenerated by the Lane 13 CRLF
procedure: manifest SHA-256
`dbaeae79a16b82caee3ffa781d681d5a7929cc48855f310379cbfd6256cea1cc`,
488 files, 488 CRLF and 0 bare LF; the `costs.jsonl` digest is unchanged.
(3) Standing rule (Gate C): a manifest generator MUST assert that every path
it lists is git-tracked (`git ls-files`) before writing `SHA256SUMS.txt`,
so a pre-existing `.gitignore` rule can never silently drop an evidence
file again. This is deferred to a future Gate C lane; no generator code
changes here. It is recorded in `LANE14-REPORT.md` §9.
(4) Rulings 29 and 30 were issued during execution and recorded in lane
evidence (`lane14-evidence/DEVIATIONS.md`, `cost_report.json`); they are
not re-copied into this append-only record.
(5) Lanes 13, 14, 15, 16, and 17 were merged into main by the human with
`--no-ff`, in that order, one CI-green gate per merge. Verified at tip
`c798dda`: DB pytest 536 passed; no-DB pytest 371 passed + 165 skipped;
ruff check and format check clean. The agent does not merge or push main.
(6) Under Ruling 28(2)(ii), this ruling explicitly authorizes exactly two
doc-only commits on main, both performed by the human: one landing this
ruling's own text in `V0-NOTES.md`, and one landing the `AGENTS.md` state
refresh for the merged lanes 13-17. No other main commit is authorized
by this ruling.
Authorized by Qasim, 2026-11-27.

## Lane 20 addendum (2026-12-01) — faithfulness repair, dual-arm measurement

Tip `f1b855d` on `lane/20-faithfulness`, unmerged by design. The
pre-registered gate (Arm B >= 0.90 AND Arm B > Arm A) **FAILED**: Arm A
(pre-fix) 39/53 = 0.7358; Arm B (repaired ANALYZE) 30/40 = 0.7500. The
direction is positive (+1.4 pp) but non-significant and far below the gate.

Conclusion: over-specification was not the dominant faithfulness failure
mode. The ANALYZE rules 3/4/7 + WRITE rule 2 repair is **not merged**;
`compile-v0` stands on `main`. Evidence: `lane20-evidence/` (Gate C manifest
`c9a1b114e8922569371ef8247d57646456eb32b9763b5da3c3f12e55d6f4b0b8`); the
`PROMPT-CHANGELOG.md` entry is retained as the diagnosis record only.

Any further round requires a new written hypothesis from residual
failure-mode analysis of Arm B's 10 non-entailments, fresh equal-n pairs
(>= 40 per arm), and pre-registration before judging. Measurement was
judge-only from the frozen checkpoints; no claims were redrafted. Actual
spend $0.00; cumulative shadow $0.41730530 at production list prices.

Authorized by Qasim, 2026-12-01.

Ruling 32 (2026-12-07) — CRM-1 prompt additions; qa-v0 untouched.
Extends the Ruling 20 digest-asset list; follows the prompt-governance
rule in src/wikimind/qa/prompts.py's module docstring (any change —
including whitespace — requires a new governance instruction and a
digest update); amends no prior ruling's text.

1. Three new pinned prompts land: qa-v1 (conversational compose,
   call_site qa.chat), qa-rewrite-v1 (follow-up rewrite, qa.rewrite),
   and qa-summarise-v1 (G1 summary generation, qa.summarise) — verbatim
   from docs/design/crm1-contract.md §c.1/§c.3/§f.4. No trailing
   newline; SHA-256 digests pinned in the owning lanes' tests (new
   tests, distinct from the qa-v0 digest test, which is untouched).
2. qa-v0 (QA_ANSWER_PROMPT, build_user_message) is byte-identical after
   CRM-1; its golden digest test must pass unmodified. Any future
   change to any pinned prompt requires a new ruling naming its
   predecessor.
3. No model pin changes: compose/rewrite/summarise use the pinned
   drafter (Ruling 12); embedder unchanged. Every new call is metered,
   shadow-priced at list (Ruling 11); CRM-1 v1 uses no judge, so
   Rulings 10/13 are unaffected and the tests/test_llm_cost.py guard
   is untouched.
4. Citations displayed from any CRM-1 turn are machine-verified against
   the refs supplied to the model before display (Rulings 21/22/24
   extended to chat turns; full-UUID claim_id in structured output).
Authorized by Qasim, 2026-12-07.
