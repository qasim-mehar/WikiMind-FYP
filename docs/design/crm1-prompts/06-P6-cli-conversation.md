# P6 — CLI conversation support

- **Order:** Wave 2 · run in PARALLEL with P5, P7
- **Depends on:** P0 + all Wave 1 lanes merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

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
