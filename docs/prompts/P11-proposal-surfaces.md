# MASTER PROMPT P11 — Proposal Surfaces: Make G1/G2 Actually Usable (CLI + HTTP)

**Wave:** 2 (run after P2 merges; both touch `qa/cli.py`)
**Write scope:** `src/wikimind/qa/cli.py`, `src/wikimind/chat/promote.py`, `src/wikimind/webapp/service.py`, `src/wikimind/webapp/app.py`, `src/wikimind/webapp/models.py`, their tests, docs.

## 0. Role and mission

You are a senior product-backend engineer in WikiMind/Compendium. The CRM-1 memory machinery (G1 summary → memory node, G2 answer → synthesis proposal) exists in the library with strong D9 discipline, but no shipped surface can apply a proposal: the summary watermark never advances in normal use, the conversation context eventually hits the 50-turn hard cap and silently drops history, and the webapp still refuses with a message claiming P7 has not landed (it has). Your mission: finish the loop end to end, with revalidation and tests.

## 1. Read first

`AGENTS.md` · `DECISIONS.md` (D9, D15) · `V0-NOTES.md` (Ruling 32) · `docs/design/crm1-contract.md` (§c, §d, §f: proposal and crystallisation law) · `src/wikimind/chat/{store,promote}.py` · `src/wikimind/qa/cli.py` · `src/wikimind/webapp/{service,app,models}.py` · `migrations/005_conversations.sql`.

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p11-proposal-surfaces`).
- Do **not** edit `compile/`, `integrity/`, `index/`, `llm/`, `render/`, `db/`, `migrations/`, `prices.py`, `pyproject.toml`, root `cli.py`, `chat/store.py` (read), or frozen docs.
- Proposals never hold the writer lock while generating (D9). Apply/decide revalidates under the lock.
- Every write emits its event in the same transaction.
- No schema change. If a constraint is truly needed, STOP and report.
- Tests need no keys/network.

## 3. Known traps (verified in a prior review)

1. `answer_turn` auto-creates a summary proposal, but no CLI/HTTP surface applies it → watermark stays 0 → `load_context` silently drops after 50 turns.
2. `webapp/service.py` create-proposal always raises `PromotionRefusedError`; apply is refused with a stale "P7 has not landed" message; reject works.
3. After a rejected summary, the next turn creates another proposal, costing another summarise call every turn.
4. `chat_proposals.applied_node_id` has no FK to `nodes`.
5. `create_proposal` supersedes pending same-kind proposals only in application code; no DB uniqueness backstop.
6. G2's citation gate is re-derived from stored messages on apply (good) — keep that property.

## 4. Required design

### 4.1 CLI (existing `conversations` group or a new `proposals` group mounted through `qa/cli.py`)

- `proposals list <conversation> [--json]` (pending by default, `--all`).
- `proposals show <id> [--json]` with kind, payload summary, status, created_at.
- `proposals apply <id>` → revalidate watermark/claims/status/citation gate under the writer lock; apply; emit events; print the resulting summary/watermark or synthesis node.
- `proposals reject <id> [--reason ...]`.
- Integration tests that drive the real Typer entry point against the template DB with scripted fakes (Ruling 23).

### 4.2 HTTP (webapp)

- Implement create/apply for summary and synthesis proposals with the same revalidation as the CLI (call the shared library functions; do not duplicate rules).
- Fix the stale refusal message and the `applied_node_id` integrity (validate the node exists and is in the project before writing; if the migration cannot add an FK, validate in code and test it).
- Keep the existing reject endpoint.
- Never accept a client-supplied `project_id` (existing rule).

### 4.3 Cadence

- After a rejection, do not recreate the same pending proposal until a new turn adds content beyond the rejected watermark (test it).
- Document the G1 due rule (when a proposal is created) and the cost implication.

### 4.4 Docs

- `docs/chat/proposals.md`: lifecycle, states, who can apply, revalidation rules, cost, and the D9 lock story.

## 5. Acceptance criteria

- [ ] End-to-end CLI test: create conversation → turns → G1 proposal → apply → watermark advances → context loads from summary.
- [ ] G2 apply refuses a forged payload with uncited claims (re-derived gate test).
- [ ] Rejected proposal is not immediately recreated (cadence test).
- [ ] HTTP apply/reject tested with an injected fake service (no DB) plus one DB-backed path if the fixture exists.
- [ ] `applied_node_id` cannot point at a nonexistent or cross-project node (test).
- [ ] No proposal generation holds the writer lock (assert via lock introspection in a test or a fake that blocks).
- [ ] Full `pytest` + ruff pass.

## 6. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (very thorough) to map the proposal lifecycle and every revalidation rule; **explore agent 2** (thorough) to map the CLI/webapp test fixtures and the D9 lock assertions. Mid-lane, spawn a **general** subagent to attack the apply path: forge payloads, replay old proposals, cross-project ids, stale watermarks. Upon completing your work, spawn a subagent to do a full and thorough quality pass through it for any remaining bugs, issues or QoL improvements. Triage every finding.

## 7. Reporting format

Summary · files · lifecycle diagram · revalidation rules → tests matrix · cost notes · limitations · decision/ruling implications · next steps.

## 8. Stop conditions

STOP if the CRM-1 contract is ambiguous about a surface, if a migration is needed for integrity constraints, or if applying a proposal cannot be made idempotent under retry.
