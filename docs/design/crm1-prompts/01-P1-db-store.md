# P1 — DB migration + conversation store

- **Order:** Wave 1 · run in PARALLEL with P2, P3, P4
- **Depends on:** P0 merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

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
