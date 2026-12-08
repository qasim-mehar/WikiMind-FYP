# P2 — QA engine: router, rewriter, qa-v1 turn

- **Order:** Wave 1 · run in PARALLEL with P1, P3, P4
- **Depends on:** P0 merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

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
