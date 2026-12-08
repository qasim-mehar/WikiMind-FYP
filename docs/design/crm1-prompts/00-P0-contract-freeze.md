# P0 — Contract & governance freeze

- **Order:** Wave 0 · paste FIRST, alone
- **Depends on:** none — merge this lane before Wave 1 starts
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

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
