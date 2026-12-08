# CRM-1 Prompts — paste order

One prompt per file. Paste each file's prompt block as the first message of a **separate conversation**, in its own worktree. Never share a checkout between parallel sessions.

## Order

| Step | File | Paste when | Parallel with |
|---|---|---|---|
| 1 | [00-P0-contract-freeze.md](00-P0-contract-freeze.md) | FIRST, alone | — merge before Wave 1 |
| 2 | [01-P1-db-store.md](01-P1-db-store.md) | Wave 1 | 02, 03, 04 (4 conversations at once) |
| 2 | [02-P2-qa-engine.md](02-P2-qa-engine.md) | Wave 1 | 01, 03, 04 |
| 2 | [03-P3-web-ui.md](03-P3-web-ui.md) | Wave 1 | 01, 02, 04 |
| 2 | [04-P4-multiturn-eval.md](04-P4-multiturn-eval.md) | Wave 1 | 01, 02, 03 |
| 3 | [05-P5-fastapi-endpoints.md](05-P5-fastapi-endpoints.md) | Wave 2 (after all Wave 1 merged) | 06, 07 |
| 3 | [06-P6-cli-conversation.md](06-P6-cli-conversation.md) | Wave 2 | 05, 07 |
| 3 | [07-P7-crystallisation-okf.md](07-P7-crystallisation-okf.md) | Wave 2 | 05, 06 |
| 4 | [08-final-verification.md](08-final-verification.md) | LAST, alone | — after P5+P6+P7 merged |

## Visual

```
00 P0 (alone)
  └─ merge
       ├─ 01 P1 (DB)        ┐
       ├─ 02 P2 (QA)        │ parallel
       ├─ 03 P3 (Web)       │ (4 separate conversations)
       └─ 04 P4 (Eval)      ┘
  └─ merge all Wave 1
       ├─ 05 P5 (API)       ┐
       ├─ 06 P6 (CLI)       │ parallel
       └─ 07 P7 (Memory)    ┘ (3 separate conversations)
  └─ merge all Wave 2
       └─ 08 Final verification (alone)
```

Combined single-file version: [../crm1-master-prompts.md](../crm1-master-prompts.md)
