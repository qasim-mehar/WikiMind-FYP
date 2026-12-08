# P5 — FastAPI service endpoints

- **Order:** Wave 2 · run in PARALLEL with P6, P7
- **Depends on:** P0 + all Wave 1 lanes merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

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
