# CRM-1 Master Prompts — Parallel Implementation Campaign (Conversational Research Memory)

> **How the §7 ordering was fixed:** the independent quality-pass subagent spawns **before** the commit (step 7), findings are remediated, gates re-run, and only then commit (step 8). Reviewing already-committed code would push findings into follow-up messes; pre-commit review lands fixes inside the same clean commit.
>
> Every prompt below follows: `1 Anchors → 2 Mission → 3 Law → 4 Files → 5 Tests → 6 Green Gates (pre-commit) → 7 Spawn independent quality subagent → 8 Remediate + commit`.
>
> **Worktree rule (standing):** one worktree per conversation/session. Never share a checkout between parallel sessions.

## Paste order (separate conversations)

| Step | Paste | Conversation | Merge gate before next wave |
|---|---|---|---|
| 1 | **P0** below | New conversation, alone | Human merges `lane/crm1-contract` (contract freeze) |
| 2 | **P1, P2, P3, P4** below | 4 separate conversations, in parallel (one per worktree) | Human merges all four lanes |
| 3 | **P5, P6, P7** below | 3 separate conversations, in parallel | Human merges all three lanes |
| 4 | Final verification (prompt at bottom) | 1 new conversation | Full gates green on merged `main` |

| Prompt | Lane | Branch | Wave | Owns (write scope) |
|---|---|---|---|---|
| P0 | Contract + governance freeze | `lane/crm1-contract` | 0 (first, alone) | `docs/design/crm1-contract.md`, `docs/design/crm1-rulings-draft.md` |
| P1 | DB migration + conversation store | `lane/crm1-db` | 1 | `migrations/005_*`, `src/wikimind/chat/store.py`, `tests/test_chat_store.py` |
| P2 | QA engine: router/rewrite/qa-v1 | `lane/crm1-qa` | 1 | `src/wikimind/qa/chat.py`, qa-v1 additions in `prompts.py`, `tests/test_qa_chat*.py` |
| P3 | Web UI transcript + demo stopgap | `lane/crm1-web` | 1 | `web/**` only |
| P4 | Multi-turn eval fixtures/harness | `lane/crm1-eval` | 1 | `tests/golden/multiturn/**`, `tests/test_chat_multiturn_eval.py` |
| P5 | FastAPI service endpoints | `lane/crm1-api` | 2 | `src/wikimind/webapp/{service,models,app}.py`, `tests/test_webapp_chat.py` |
| P6 | CLI `--conversation` + REPL | `lane/crm1-cli` | 2 | `src/wikimind/qa/cli.py`, `tests/test_qa_cli_chat.py` |
| P7 | Crystallisation: brief/promote/OKF | `lane/crm1-memory` | 2 | `src/wikimind/chat/{brief,promote,okf_export}.py`, their tests |

**Merge order (human):** `P0 → (P1 ∥ P2 ∥ P3 ∥ P4) → (P5 ∥ P6 ∥ P7) → final verification`.

**Standing notes for every lane:**
1. If the frozen contract in `docs/design/crm1-contract.md` is wrong, STOP and amend via P0's owner — never fork an interface locally.
2. Each prompt's §7 subagent gets a *fresh* context with only the diff + test output, so the review is genuinely independent. The subagent is read-only; the implementing agent remediates.

---

## P0 — Contract & governance freeze (paste FIRST, alone)

```text
WORKTREE: git worktree add ../WikiMind-CRM0 -b lane/crm1-contract origin/main && cd ../WikiMind-CRM0

1. CONTEXT ANCHORS
- AGENTS.md §0–§6 (orientation, vocabulary, decisions index), §10–§11 (workflow, hard rules)
- DECISIONS.md D1–D14, esp. D2–D5, D11–D14 positioning paragraph
- PROJECT.md §6.4 invariants, §7 two graphs, §10.2 query protocol steps 1–9, §10.5/memory M3
- docs/contracts/schema.md (frozen — READ ONLY in this lane), docs/contracts/llm-client.md
- V0-NOTES.md rulings R10/R11/R13/R14 (judge, shadow pricing, version materialisation)
- References (ideas only, do not copy code; nashsu is GPL): nvk/llm-wiki AGENTS.md Principles 1–18 + Lint/Sessions sections; rohitg00 gist "LLM Wiki v2" (lifecycle tiers, critique thread); GoogleCloudPlatform/open-knowledge-format SPEC.md §5/§11/§12
- CRM-1 design as presented in chat (north-star loop, memory tiers G1–G3, turn state machine, §5 contracts) — this lane turns it into the frozen interface spec

2. MISSION
Freeze CRM-1's cross-lane contracts so 7 parallel lanes can build against them without drift.
OUT OF SCOPE: any code, any schema migration, editing any frozen doc (DECISIONS/PROJECT/contracts/V0-NOTES) — produce draft ruling entries as NEW files for human sign-off only.

3. LAW COMPLIANCE
- No frozen-file edits from a lane branch (AGENTS.md §11); V0-NOTES is append-only — drafts only, human applies.
- Vocabulary exact: node never "chunk"; replay ≠ regeneration ≠ tombstone (D5).
- Every contract you freeze must state its guard: writer-lock path, project_id scoping, verified=human/process-only, signals-not-scores (OKF), supersession-not-deletion.

4. FILE PLAN
CREATE docs/design/crm1-contract.md — the single freeze document containing:
  a) SQL DDL for conversations/messages exactly as CRM-1 §3 (columns, CHECKs, UNIQUE(conversation_id,seq))
  b) Python interface signatures: ConversationStore protocol (create/append/get/list/load_context/update_summary), answer_turn(...) -> ChatTurnResult, classify_turn(...)->TurnKind, rewrite_followup(...)->RewriteResult{standalone_question, ambiguous, clarifying_question}
  c) Prompt qa-v1 full text + build_chat_user_message layout (<conversation>/<question>/<untrusted>) + tier rules A/B/C/meta + epistemic labels
  d) HTTP JSON schemas for the 4 endpoints + CLI flags (--conversation, chat REPL commands)
  e) TypeScript mirror types (Conversation, Message, ChatTurnResult) for web lanes
  f) Compaction policy numbers (max_turns default, summary watermark rule, promote thresholds)
CREATE docs/design/crm1-rulings-draft.md — ready-to-paste D15 entry + prompt-change ruling + contract-amendment note, each naming the entry it amends.
No other files.

5. TEST PLAN
- Fixture: a runnable conformance checklist table mapping each contract clause -> the test that will pin it (filled by lanes P1–P7 later; you define rows).
- Pin in the contract: exact JSON field names/types are frozen; any lane deviation requires amending this doc first.

6. GREEN GATES (pre-commit)
- .venv python -m ruff check . && ruff format --check . (repo must still be clean — docs only)
- Confirm: git status shows ONLY the two new docs files; git diff on frozen paths is empty.

7. INDEPENDENT QUALITY PASS
Spawn a fresh, read-only subagent (no edits). Give it: this prompt, your two files, and AGENTS.md §11. It must return BLOCKER/MAJOR/MINOR findings checking: frozen-doc compliance, contract completeness (every lane can code from this alone?), D5/D6/OKF-law coverage, numeric policies present. Paste its verdict verbatim in your report.

8. REMEDIATE + COMMIT
Fix all BLOCKER/MAJOR findings, re-run gates, then commit:
crm1(docs): freeze CRM-1 contracts and draft D15/prompt rulings

STOP after commit and report. Do not merge. The human merges P0 before Wave 1 starts.
```

---

## P1 — DB migration + conversation store (Wave 1)

```text
WORKTREE: git worktree add ../WikiMind-CRM1 -b lane/crm1-db origin/main && cd ../WikiMind-CRM1

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §a (DDL) + §b (store protocol) — FROZEN, code to it exactly
- AGENTS.md §5 vocabulary, §8 data model, §11 data-integrity rules
- docs/contracts/schema.md conventions (project_id, UUID PKs, CHECK enums, LF endings)
- src/wikimind/db/migrations.py, locks.py (with_writer_lock), checks.py; migrations/000–004 for style
- src/wikimind/integrity/events.py + jobs.py (existing append/audit patterns to mirror)

2. MISSION
Ship migration 005_conversations.sql and the ConversationStore so turns persist append-only per project.
OUT OF SCOPE: QA logic, prompts, API/CLI/UI, synthesis/memory-node writing, editing frozen contracts (DDL comes from the frozen CRM-1 contract; if blocked, STOP and report BLOCKED).

3. LAW COMPLIANCE
- project_id uuid NOT NULL on both tables; every query scoped by it (D6).
- All writes via with_writer_lock(project_id); reads lock-free.
- Append-only: no UPDATE/DELETE of messages except summary watermark on conversations; every append emits an events row (kind conversation.message_appended).
- Migration LF endings; SHA-256 verified runner must pass db check.

4. FILE PLAN
CREATE migrations/005_conversations.sql (DDL verbatim from contract §a)
CREATE src/wikimind/chat/__init__.py, src/wikimind/chat/store.py (ConversationStore protocol + SqlConversationStore: create_conversation, append_message, get_conversation, list_conversations, load_context(conversation_id, max_turns) honouring summary_through_seq, update_summary; dataclasses Conversation/Message)
CREATE src/wikimind/chat/errors.py
MODIFY src/wikimind/cli.py ONLY if a new sub-app mount is needed (prefer none — store is library-level)
TESTS: tests/test_chat_store.py
Do NOT touch qa/, webapp/, web/, compile/.

5. TEST PLAN (fixtures first — write failing tests, then implement)
- Round-trip: create -> append user+assistant -> load_context returns seq order, summary watermark respected
- Isolation: messages of conversation A never returned for B; cross-project id rejected
- Append-only: attempt to mutate/delete a message via store API fails/raises
- Audit: each append writes exactly one events row with project_id
- Concurrency shape: two appends under lock get distinct monotone seq values; UNIQUE constraint holds
- Migration: fresh DB migrates 000->005; db check exits 0 (skip cleanly without WIKIMIND_DB like existing db tests)

6. GREEN GATES (pre-commit)
- .venv python -m ruff check . && ruff format --check .
- .venv python -m pytest tests/test_chat_store.py -q
- TABLE=<sandbox db> wikimind db migrate && wikimind db check (exit 0)
- Full suite if time permits: .venv python -m pytest -q

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent with the diff + test output. Check: project_id scoping on EVERY query, lock usage on every write, seq race, watermark edge cases (load before any summary, summary beyond last seq), SQL injection surface (parameterised only), migration idempotency/hash behaviour. Return BLOCKER/MAJOR/MINOR; no edits by the subagent.

8. REMEDIATE + COMMIT
Fix BLOCKER/MAJOR, re-run gates, commit:
crm1(db): add conversations/messages migration and append-only store
```

---

## P2 — QA engine: router, rewriter, qa-v1 turn (Wave 1)

```text
WORKTREE: git worktree add ../WikiMind-CRM2 -b lane/crm1-qa origin/main && cd ../WikiMind-CRM2

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §b/§c/§f — FROZEN signatures, qa-v1 text, tier rules, budgets
- src/wikimind/qa/pipeline.py (answer_question — DO NOT change its signature/behaviour; V0 eval depends on it), prompts.py (frozen qa-v0 + digest test), verify.py, reasoning.py
- AGENTS.md §6 D3/D4/D7/D8/D12 levers; §11 model/cost rules; src/wikimind/prices.py (pins — read only)
- tests/test_qa_prompts.py, tests/test_qa_pipeline.py (patterns + pinned behaviours)

2. MISSION
Add the conversational turn engine: route -> rewrite follow-up to standalone -> retrieve (with prior-citation carry-over) -> compose qa-v1 -> verify, persisting via the P1 store protocol (code against a fake store in tests).
OUT OF SCOPE: changing qa-v0 prompt or answer_question behaviour, API/CLI/UI, promotion/G1-G2 flows (P7), model pin changes, touching prices.py/cost.py.

3. LAW COMPLIANCE
- qa-v0 stays byte-identical (digest test must pass untouched); qa-v1 is a NEW pinned prompt + version + digest update in its own test.
- Every LLM call metered (rewrite = new call site qa.rewrite via existing meter paths; no unmetered calls, judge never Gemini per R10 — you use NO judge in this lane).
- Claims block stays <untrusted> escaped (D4/D8); conversation block escaped and labelled non-authoritative vs system rules.
- Citations only from verified claims (reuse verify.py); tier B/C sections must contain zero claim refs.
- Carry-over claims re-checked active at read time; archived/retracted excluded (existing pipeline semantics).

4. FILE PLAN
CREATE src/wikimind/qa/chat.py (classify_turn deterministic-first router, rewrite_followup, answer_turn orchestrating store+pipeline pieces; ChatTurnResult/Brief dataclasses per contract §b)
MODIFY src/wikimind/qa/prompts.py (ADD qa-v1 prompt/build_chat_user_message/ChatPayload; qa-v0 untouched)
MODIFY src/wikimind/qa/pipeline.py ONLY to extract/reuse a retrieval helper if strictly needed — default: no change, import existing functions
TESTS: tests/test_qa_chat.py, tests/test_qa_chat_prompts.py
Do NOT touch db migrations, webapp, web, cli.py.

5. TEST PLAN (fixtures first, fake LLM/embedder/store — keyless)
- Follow-up: "What are its limitations?" after Transformer turn -> rewritten standalone names the paper; retrieval seeded from rewrite (assert embed input == standalone, raw also stored)
- Ellipsis: "and in 2024?" resolves against history; Compare: "compare those two" pulls both prior topics
- Carry-over: prior cited claim reused when still active; dropped when fake store marks node archived
- Ambiguous: hopeless pronoun with empty history -> clarifying-question turn, no retrieval, no fake answer
- Tiers: general question -> tier-C labelled, ZERO citations, no c- refs in text; mixed -> cited part verified, general part ref-free; invented ref in fake payload -> stripped + counted (verify.py reuse)
- Meta: "summarise above" answered from conversation with no retrieval embeddings billed
- Regression: existing qa-v0 digest + pipeline tests untouched/green

6. GREEN GATES (pre-commit)
- .venv python -m ruff check . && ruff format --check .
- .venv python -m pytest tests/test_qa_chat.py tests/test_qa_chat_prompts.py tests/test_qa_prompts.py tests/test_qa_pipeline.py -q

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: qa-v0 byte-identity (ask it to diff), meter coverage on every new LLM call, injection surface (history/claims escaping), tier leakage (general text carrying refs), ambiguous-path cost (no wasted retrieval), determinism. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(qa): add conversational turn engine with qa-v1 router and follow-up rewrite
```

---

## P3 — Web UI: real transcript chat + demo stopgap (Wave 1)

```text
WORKTREE: git worktree add ../WikiMind-CRM3 -b lane/crm1-web origin/main && cd ../WikiMind-CRM3/web

1. CONTEXT ANCHORS
- web/AGENTS.md (Next.js version warnings — read node_modules/next/dist/docs guides for touched APIs FIRST)
- docs/design/crm1-contract.md §d/§e (HTTP + TS types — FROZEN shapes)
- web/src/lib/types.ts, components/providers.tsx, components/ask/ask-workspace.tsx, app/api/ask/route.ts, lib/server/store.ts, lib/use-corpus.ts, globals.css (token system)
- web/README.md (demo-vs-engine section — you are shrinking that gap, not hiding it)

2. MISSION
Turn single-pair Threads into persistent multi-turn Conversations in the UI, and make the demo engine history-aware as the stopgap until P5 API lands.
OUT OF SCOPE: Python engine changes, real-engine wiring beyond the contract endpoints, auth, new pages beyond chat/history adjustments, restyling tokens.

3. LAW COMPLIANCE
- Design tokens only from globals.css @theme; transform/opacity motion + prefers-reduced-motion; :focus-visible on every control (existing web law).
- Never fabricate citations in demo mode: demo answers are labelled demo; tier badges (Grounded/General/Insufficient) rendered from server fields, never inferred client-side.
- localStorage migration is additive: v1 threads convert to 2-message conversations, nothing dropped silently.

4. FILE PLAN
MODIFY web/src/lib/types.ts (Conversation/Message/ChatTurnResult mirroring contract §e; keep Thread as deprecated alias during migration)
MODIFY web/src/components/providers.tsx (appendMessage(conversationId,msg) replaces addThread-as-new-conversation; v1->v2 storage migration THREADS_KEY bump)
MODIFY web/src/components/ask/ask-workspace.tsx (render full transcript, per-turn badges + citation chips, Memory panel stub bound to brief, composer appends to ACTIVE conversation)
MODIFY web/src/components/ask/composer.tsx ONLY if props need conversation context
MODIFY web/src/app/api/ask/route.ts + web/src/lib/server/store.ts (demo ask(question, history): expand follow-up terms from prior turns' entities/citations before scoring; label mode:"demo" honestly)
MODIFY web/src/app/history/page.tsx + lib/group-threads.ts (group conversations, not pairs)
TESTS: web/src/lib/server/store.test.ts or existing test setup if present (otherwise add node:test-compatible unit tests for migration + history-aware scoring); manual route checks per web/README
Do NOT touch src/wikimind/**.

5. TEST PLAN
- Migration fixture: seeded v1 localStorage payload -> loads as conversations with user+assistant messages intact
- Follow-up fixture (demo): Q1 about Transformer -> follow-up "What are its limitations?" returns cited claims (history expansion), where bare-question scoring returned none
- Transcript: two submits render 4 bubbles in one conversation; starting a new conversation does not leak prior context into demo scoring
- Badges: sufficient=false renders insufficiency card; general-tier (when API provides) renders distinct label with no citation list
- Responsive/a11y sweep: <1024px drawer, focus-visible, reduced-motion (manual checklist in PR.)

6. GREEN GATES (pre-commit)
- npm run build (in web/) must pass; npx tsc --noEmit
- Demo unit tests green; manual: /ask two-turn demo flow on npm run dev

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: context-loss bugs (any path still creating a new thread per submit), migration data loss, hydration/localStorage edge cases, token/focus/reduced-motion compliance, demo honesty labelling. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(web): make chat multi-turn with conversation migration and history-aware demo
```

---

## P4 — Multi-turn evaluation harness (Wave 1)

```text
WORKTREE: git worktree add ../WikiMind-CRM4 -b lane/crm1-eval origin/main && cd ../WikiMind-CRM4

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §b/§c/§f (turn contract, tiers, budgets)
- V0_PROTOCOL.md (frozen — mirror its metric discipline, do not edit), lane13-evidence/ + lane14-evidence/ layouts, LANE14-REPORT.md (scoring/report conventions)
- src/wikimind/qa/ fakes usage in tests (FakeEmbedder/fake drafter patterns), AGENTS.md §10 verify commands

2. MISSION
Build the multi-turn golden set + harness that gates CRM-1: scripted conversations scored for resolution, citation integrity, tier honesty, and cost.
OUT OF SCOPE: engine changes (report gaps, never fix engine code in this lane), editing V0_PROTOCOL or lane13/14 evidence, live LLM runs by default (fakes only; live behind explicit env flag like WIKIMIND_LIVE).

3. LAW COMPLIANCE
- Legal sources only for any real-corpus fixtures (Semantic Scholar/arXiv/Retraction Watch per AGENTS).
- Evidence manifests (SHA256SUMS, CRLF) follow Ruling 31 if you produce an evidence dir.
- Harness must be deterministic with fakes: no network/keys in CI path.

4. FILE PLAN
CREATE tests/golden/multiturn/ (>=24 conversation fixtures: anaphora, ellipsis, compare-previous, topic-shift isolation, meta-summarise, generic tier-C, mixed tier-B, archived-claim carry-over-drop, ambiguous->clarify; each fixture: turns[], expected_rewritten[], expected_tier, allowed/forbidden citation refs, max_cost_units)
CREATE tests/test_chat_multiturn_eval.py (runs fixtures through answer_turn with fakes; emits per-case PASS/FAIL + aggregate metrics: resolution accuracy, citation precision, fabricated-ref count target 0, tier accuracy, cost/turn)
CREATE docs/design/crm1-eval-report-template.md (report shape mirroring LANE14-REPORT.md)
Do NOT modify engine code; if the harness exposes engine bugs, encode them as xfail(strict) with issue notes in the fixture.

5. TEST PLAN (you ARE the test plan — pin these behaviours)
- All fixture classes above; summary assertion: fabricated_refs == 0 across the whole set (hard gate)
- Isolation case proves conversation B never sees conversation A terms
- Cost case: meta turns bill zero retrieval embeddings

6. GREEN GATES (pre-commit)
- .venv python -m pytest tests/test_chat_multiturn_eval.py -q (xfails documented, zero unexpected failures)
- .venv python -m ruff check . && ruff format --check .

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: fixture coverage vs contract §c tier rules, false-confidence risks (fixtures that pass for wrong reasons), determinism, manifest correctness. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(eval): add multi-turn golden harness with citation-integrity gate
```

---

## P5 — FastAPI service endpoints (Wave 2)

```text
WORKTREE: git worktree add ../WikiMind-CRM5 -b lane/crm1-api origin/main && cd ../WikiMind-CRM5

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §a–§f (frozen); P1 store + P2 answer_turn interfaces (merge order: after P1/P2)
- src/wikimind/webapp/app.py, service.py, models.py, config.py (loopback guards, live-corpus refusal — NON-NEGOTIABLE)
- src/wikimind/qa/chat.py (answer_turn), src/wikimind/chat/store.py (ConversationStore)

2. MISSION
Expose conversations over the existing local FastAPI webapp: create/list/get/promote-stub endpoints delegating to store + answer_turn.
OUT OF SCOPE: Next.js proxy code (P3's successor task), auth/public binding, promotion implementation (P7), schema changes.

3. LAW COMPLIANCE
- Loopback-only bind + FORBIDDEN_DB_NAMES live-corpus refusal unchanged; WIKIMIND_LIVE required for real calls.
- Isolated cost ledger path reused; every endpoint metered through existing clients.
- project_id from server config only — never accept project_id from request bodies.

4. FILE PLAN
MODIFY src/wikimind/webapp/service.py (WebService protocol += create/list/get conversation + post_message; SqlWebService wires SqlConversationStore + answer_turn; injected fakes for tests)
MODIFY src/wikimind/webapp/models.py (request/response views mirroring contract §d)
MODIFY src/wikimind/webapp/app.py (routes POST/GET /conversations, GET /conversations/{id}, POST /conversations/{id}/messages)
TESTS: tests/test_webapp_chat.py (TestClient + injected fake store/asker — keyless, DB-free like existing webapp tests)
Do NOT touch qa/, chat/, web/.

5. TEST PLAN
- CRUD happy path + 404/400 shapes match contract §d exactly
- Post message persists both turns (fake store assertions) and returns verified citations only
- Live-guard: without WIKIMIND_LIVE, real asker path refuses (existing pattern)
- Request-smuggled project_id is ignored/rejected

6. GREEN GATES (pre-commit)
- .venv python -m pytest tests/test_webapp_chat.py tests/test_webapp.py -q
- .venv python -m ruff check . && ruff format --check .

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: guard regressions (bind/db-name/live), project scoping, error-shape leakage (redact()), fake-vs-real wiring divergence. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(api): expose conversation endpoints on the local webapp service
```

---

## P6 — CLI conversation support (Wave 2)

```text
WORKTREE: git worktree add ../WikiMind-CRM6 -b lane/crm1-cli origin/main && cd ../WikiMind-CRM6

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §b/§d; src/wikimind/qa/cli.py (existing ask, --json V4 contract — MUST stay byte-compatible for one-shot calls), src/wikimind/cli.py mounting + cost-mirror guard
- src/wikimind/qa/chat.py answer_turn; src/wikimind/chat/store.py

2. MISSION
Add conversation continuity to the CLI: `wikimind ask --conversation <id> "<text>"`, `wikimind ask --new-conversation`, list/show commands, and a minimal `wikimind chat` REPL — all over answer_turn.
OUT OF SCOPE: web/API code, changing default one-shot ask output or --json shape, schema changes.

3. LAW COMPLIANCE
- Root cost-mirror guard untouched; live-corpus protections unchanged.
- One-shot `ask` without flags behaves byte-identically (existing tests are the pin).
- REPL must persist each turn before prompting for the next (crash-safe), Ctrl-D exits cleanly.

4. FILE PLAN
MODIFY src/wikimind/qa/cli.py (optional --conversation/--new-conversation on ask; new `conversations` subcommands list/show; `chat` REPL loop; human + --json renderers for turns)
TESTS: tests/test_qa_cli_chat.py (fake store/drafter; Typer CliRunner patterns from existing CLI tests)
Do NOT touch pipeline.py, prompts.py, webapp/, web/.

5. TEST PLAN
- One-shot regression: existing CLI tests green unchanged
- Two sequential --conversation invocations: second turn's rewrite uses first (fake assertions), transcript show prints both
- REPL: scripted stdin of 2 turns + EOF persists 4 messages
- Ambiguous follow-up in REPL prints clarifying question as its own turn

6. GREEN GATES (pre-commit)
- .venv python -m pytest tests/test_qa_cli_chat.py tests/test_qa_cli.py -q (adjust names to actual existing files)
- .venv python -m ruff check . && ruff format --check .

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: --json contract drift, guard bypass paths, REPL partial-write on error, stdout pollution (prompts to stderr). BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(cli): add --conversation continuity and chat REPL to wikimind ask
```

---

## P7 — Crystallisation: brief, promotion gates, OKF export (Wave 2)

```text
WORKTREE: git worktree add ../WikiMind-CRM7 -b lane/crm1-memory origin/main && cd ../WikiMind-CRM7

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §b/§f + CRM-1 tiers/gates G1–G3; PROJECT.md §7 memory graph + §10.2 steps 8–9 + §10.5 compaction
- DECISIONS.md D3 (ledger), D5 (replay/regeneration/tombstone), D9 (proposals never hold lock)
- src/wikimind/chat/store.py, src/wikimind/compile/ (synthesis node + ledger write paths — reuse, do not fork), src/wikimind/render/versions.py (append-only versions R14)
- OKF SPEC.md §4.1/§5/§11 (signals-not-scores, generated vs verified, permissive conformance) — isolate ALL OKF format code in your one export module per PROJECT.md §3

2. MISSION
Ship the compounding loop: living brief per conversation, G1 summary compaction into a memory node, G2 file-to-synthesis through the proposal path, and OKF brief export.
OUT OF SCOPE: auto-promotion without confirmation, setting verified anywhere, new node types/edge types, touching compile pipeline internals.

3. LAW COMPLIANCE
- G1/G2 are dry-run-first with preview; G2 proposals never hold the writer lock (D9); approval applies + bumps version (existing machinery).
- Memory nodes may have empty sources (invariant exception) but MUST link their source conversation/messages; synthesis nodes cite real claims only.
- OKF export: record signals (sources consulted, usage, timestamps), derive tiers consumer-side, NEVER emit a stored confidence float; generated.by=wikimind-chat/<model>; verified only if a human verified upstream.
- Compaction summarises; it never deletes messages (audit preserved, watermark advances).

4. FILE PLAN
CREATE src/wikimind/chat/brief.py (ConversationBrief dataclass + update_brief per turn: question/findings/contradictions/gaps/sources)
CREATE src/wikimind/chat/promote.py (propose_summary (G1), propose_synthesis (G2) returning proposal/diff objects; apply-on-approval entry points)
CREATE src/wikimind/chat/okf_export.py (conversation brief -> OKF bundle dir: index.md/log.md/concept .md files; the ONLY okf-aware module)
TESTS: tests/test_chat_brief.py, tests/test_chat_promote.py, tests/test_chat_okf_export.py
CONSUME-ONLY: store/compile/render APIs. Modify nothing else without noting it as a cross-lane request in your report.

5. TEST PLAN
- Brief grows correctly turn-over-turn; contradiction between turns appears under contradictions, not overwritten (L4)
- G1: summary proposed at threshold, messages intact after apply, watermark == summary_through_seq
- G2: synthesis proposal cites only verified claim ids from the conversation; apply creates node + new version via existing paths; lock released while pending (assert via fake lock)
- OKF: exported bundle passes a conformance check mirroring SPEC §11 (type present, reserved names, unknown keys tolerated); no confidence float anywhere in frontmatter; generated/verified actors correct
- Negative: promotion of a general-tier-only conversation refuses to mint factual claims (epistemic honesty)

6. GREEN GATES (pre-commit)
- .venv python -m pytest tests/test_chat_brief.py tests/test_chat_promote.py tests/test_chat_okf_export.py -q
- .venv python -m ruff check . && ruff format --check .

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: lock discipline (D9), verified-setting paths (must be none), OKF conformance + float leakage, watermark/data-loss edges, proposal rebase behaviour. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(memory): add living brief, gated promotion, and OKF conversation export
```

---

## Final verification (paste LAST, alone, after all lanes merged to main)

```text
WORKTREE: git worktree add ../WikiMind-CRM8 -b lane/crm1-verify origin/main && cd ../WikiMind-CRM8

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md + docs/design/crm1-master-prompts.md (this campaign), AGENTS.md §10–§11, DECISIONS.md D15 (as landed)

2. MISSION
Prove the merged CRM-1 system end-to-end and report readiness honestly.
OUT OF SCOPE: new features, fixing bugs beyond trivial test/config issues (file BLOCKED report with failing cases instead), live-corpus DBs.

3. LAW COMPLIANCE
- Sandbox DB only (never wikimind_live_l3); tests keyless/offline; every gate from AGENTS.md §10.

4. FILE PLAN
CREATE docs/design/crm1-verification-report.md (results table: each gate, command, exit code, key output lines)
No code changes expected; any fix = separate one-line commit named fix(crm1): ... and noted in the report.

5. TEST PLAN
- db migrate + db check on a fresh sandbox DB from template
- Full pytest (DB) and no-DB subset; ruff check + format --check
- Multi-turn golden harness (P4) aggregate metrics vs contract budgets
- Manual smoke: CLI two-turn follow-up + web /ask two-turn flow (demo labelling honest)

6. GREEN GATES (pre-commit)
- All commands above; record exact outputs in the report.

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent to audit the report against raw command outputs (no trust-me summaries). BLOCKER/MAJOR/MINOR.

8. REMEDIATE + COMMIT
crm1(verify): record CRM-1 merged verification report
```
