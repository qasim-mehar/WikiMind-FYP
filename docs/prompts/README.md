# Parallel master prompts — the full lane set

These prompts are written to be pasted into **separate conversations**, each in its
**own worktree**, and run in parallel where file scopes allow. Every prompt is
self-contained, assumes the agent will read `AGENTS.md` / `DECISIONS.md` first, and ends
with a mandatory subagent quality pass.

## The lanes

| Lane | Prompt | What it closes | Wave |
| --- | --- | --- | --- |
| P1 | [`P1-rag-baseline-and-eval-harness.md`](P1-rag-baseline-and-eval-harness.md) | No RAG baseline, no paired harness (M1/M2 N/A) | 1 |
| P2 | [`P2-answer-time-entailment.md`](P2-answer-time-entailment.md) | Citations verified by identity, not support (M3b) | 1 |
| P3 | [`P3-removal-rederivation.md`](P3-removal-rederivation.md) | Removal is archive-and-report; M6 unmeasured | 1 |
| P4 | [`P4-retrieval-fusion.md`](P4-retrieval-fusion.md) | Retrieval substrates with no ranking policy; status-blind hits | 1 |
| P5 | [`P5-compile-hardening.md`](P5-compile-hardening.md) | Concurrent compiles double-spend; crash leaves `running`; channel accumulation | 1 |
| P6 | [`P6-config-secrets-db-safety.md`](P6-config-secrets-db-safety.md) | Two `.env` loaders, two redactors, unprotected corpus in `db reset` | 1 |
| P7 | [`P7-okf-conformance.md`](P7-okf-conformance.md) | The OKF exporter is non-conformant with the pinned spec | 1 |
| P8 | [`P8-docs-truth-refresh.md`](P8-docs-truth-refresh.md) | AGENTS.md/README drift (test counts, `web/`, `serve/`, cost claims) | 1 |
| P9 | [`P9-human-validation-kit.md`](P9-human-validation-kit.md) | No human blind audit, power check, or interview kit (needs a human) | 1 |
| P10 | [`P10-freshness-trust.md`](P10-freshness-trust.md) | `stale`/`verified`/trust tier exist only in the spec | 2 (after P3) |
| P11 | [`P11-proposal-surfaces.md`](P11-proposal-surfaces.md) | G1/G2 proposals cannot be applied on any shipped surface | 2 (after P2) |
| P12 | [`P12-serve-read-api.md`](P12-serve-read-api.md) | `serve/` never existed; no node-card projection | 2 (after P1 + P4) |

## Wave 1 (all nine in parallel)

P1–P9 have disjoint write scopes:

- P1 owns `eval/` + one root-CLI mount line.
- P2 owns `qa/`.
- P3 owns `integrity/removal.py`, `ledger.py`, the new drill module, `integrity/cli.py`.
- P4 owns `index/`.
- P5 owns `compile/` + `integrity/jobs.py`.
- P6 owns `config.py`, `llm/{secrets,guard}.py`, `db/reset.py` (root `cli.py` is P1's this wave).
- P7 owns `chat/okf_export.py`.
- P8 owns `AGENTS.md`, `README.md`, `README.dev.md`.
- P9 owns `docs/validation/`, `validation-evidence/`, `tools/validation/`.

## Wave 2 (after their dependencies merge)

- **P10** needs P3's `integrity/cli.py`.
- **P11** needs P2's `qa/cli.py`.
- **P12** needs P1's root-CLI mount and P4's retrieval fusion.

Run wave 2 only after the relevant wave-1 branch is merged into your working base, or
resolve the overlap deliberately.

## Shared rules baked into every prompt

1. Read `AGENTS.md`, `DECISIONS.md`, and the relevant frozen contracts first.
2. Work in a dedicated worktree on a dedicated lane branch (standing governance rule).
3. Never edit frozen documents (`DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`,
   `PRE_REGISTRATION.md`, `docs/contracts/*`). If a contract change is genuinely
   required, **STOP** and report a proposal.
4. Every LLM call goes through the cost meter; tests never need keys or network.
5. Verify with `ruff check .`, `ruff format --check .`, and `pytest` before handing back.
6. Use subagents: parallel explore agents before coding, an adversarial red-team agent
   mid-lane, and the mandatory quality-pass subagent at the end.

## What "done" means

Not "the code compiles". Each prompt defines done as **a measurement with an honest
report** (CIs, calibration numbers, drill results, recall tables, conformance checks).
A negative result reported honestly is an acceptable outcome in every lane.
