# CRM-1 Rulings — DRAFT for human sign-off (do not apply from a lane)

Status: **draft**. Prepared by P0 lane `lane/crm1-contract`, 2026-12-07.
Frozen documents (`DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`,
`PRE_REGISTRATION.md`, `docs/contracts/*`, `V0-NOTES.md`) MUST NOT be
edited from a lane branch (AGENTS.md §11). A human applies the entries
below verbatim (adjusting the adoption date) in a governance commit on
`main`. Each entry names the entry it amends or extends, per house law.

Companion: `docs/design/crm1-contract.md` (frozen interface spec v1,
pending this adoption).

---

## Draft D15 — for `DECISIONS.md` (append after D14)

```markdown
## D15 — Conversational research memory is a memory-graph layer over the compiled wiki

Status: Adopted. Authorized by: Qasim, <ADOPTION DATE>.

Amends:
- D14 — supplements Stage 1 scope only: the Python library/CLI/Postgres
  engine gains a conversational layer (conversations, multi-turn QA) on
  the surfaces that already exist (CLI + local-only webapp/web prototype).
  D14's "no web UI, no auth, no graph view" product scope is unchanged;
  CRM-1 does not reopen it. The full V0 evaluation under V0_PROTOCOL.md
  remains the measurement gate (D14 stands).
- D2/D3 — positioning only: conversation turns are memory-graph state
  (PROJECT.md §7), never Level-1/Level-2 knowledge content. Durable chat
  answers enter the graph only as proposals (G2 synthesis) through the
  existing claim-ledger paths; equivalence still compares ledgers (D3).
- D6 — narrowed for exactly two named columns: `messages.citations`
  (a per-turn verified-citation snapshot) and `conversations.brief`
  (derived living-brief state) are JSONB answer/derived state, not graph
  provenance. D6's join-table rule for all graph provenance
  (node_sources/edge_sources) is unchanged.
- D11 — the follow-up rewrite and on-due summarisation are metered
  calls (`qa.rewrite`, `qa.summarise`) counted inside the existing
  per-query envelope ($0.02 gate / $0.01 target per turn, shadow-priced
  per Ruling 11). No new envelope is created.

Decision:
1. Conversations persist append-only per project (migration 005 adds
   `conversations`, `messages`, `chat_proposals`; see the schema note
   below). Messages are never edited or deleted; summary compaction
   advances a watermark and supersedes raw context without deleting
   history.
2. Multi-turn QA is a new layer over the unchanged one-shot path:
   deterministic classify → (metered) rewrite → retrieve on the
   standalone question → qa-v1 compose → machine-verified citations.
   Answer tiers A/B/C/meta/clarify are computed by code, never trusted
   from model output; tier C and clarify turns carry zero citations.
   Ruling 25(1) is scoped accordingly: grounded tiers carry
   machine-verified citations; C/meta/clarify are honest zero-citation
   tiers scored on tier honesty. New CLI commands carry Ruling 23
   CLI-level integration tests. qa-v0 and `answer_question` remain
   byte/behaviour-identical.
3. Crystallisation is gated and human-confirmed: G1 summary→memory node,
   G2 answer→synthesis proposal (verified-cited turns only,
   deterministic render — no new assertions, hence no judge), G3 OKF
   brief export. No auto-promotion; proposals never hold the writer
   lock (D9); OKF export records signals, never confidence scores, and
   v1 never emits `verified` (no source field exists; verified remains
   human/process-only).
4. Interface law for lanes P1–P7 is `docs/design/crm1-contract.md` v1.
   A lane that finds it wrong STOPs and amends through P0; no local
   interface forks.
```

## Draft prompt-change ruling — for `V0-NOTES.md` (append-only; human applies)

```markdown
Ruling <NEXT NUMBER> (2026-12-07) — CRM-1 prompt additions; qa-v0 untouched.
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
```

## Draft schema-contract note — for `docs/contracts/schema.md` (human applies with D15)

```markdown
Amendment (CRM-1, authorised by D15): migration 005_conversations.sql
adds three tables exactly as specified in
docs/design/crm1-contract.md §a:
- `conversations` (id, project_id FK, title, status active|archived,
  summary, summary_through_seq >= 0, brief JSONB, timestamps;
  UNIQUE(id, project_id)),
- `messages` (append-only; seq >= 1, UNIQUE(conversation_id, seq),
  role/turn_kind/tier CHECK domains with NULL tier/turn_kind for user
  rows, verified-citation snapshot JSONB),
- `chat_proposals` (kind summary|synthesis, status
  pending|applied|rejected|superseded, payload JSONB, apply-decision
  columns; pending rows never hold the writer lock, D9).
These are memory-graph tables (PROJECT.md §7), not knowledge-graph
provenance tables. D6 is narrowed only for the two named JSONB columns
above (D15); all graph provenance remains in FK join tables. No existing
table, column, or CHECK domain changes; synthesis pages use the
pre-existing node_type value 'synthetic'. `wikimind db check` covers all
three tables from migration 005 (expected-table, enum — NULL-aware for
messages.turn_kind/tier only — and cross-project orphan checks).
```

## Contract-amendment note — governance for `crm1-contract.md` itself

```markdown
docs/design/crm1-contract.md is a frozen interface spec, not a governance
doc: it may be amended by a dated amendment section naming the clause ids
it replaces (e.g. "Amends §c.4/C9"), with human sign-off, BEFORE any lane
codes to the new shape. Amendments to this contract that change user-
visible behaviour, costs, or graph-writing paths additionally require a
DECISIONS.md entry (D16+) naming D15. `crm1-rulings-draft.md` (this file)
is consumed by the D15 governance commit and then retired; it is never
edited by lanes P1–P7.
```

## What the human sign-off must confirm before Wave 1

1. D15 text (especially the D14-supplement wording and the D6 narrowing)
   and the adoption date.
2. The next free V0-NOTES ruling number for the prompt-change ruling.
3. That migration 005 (§a verbatim) is authorised as an additive extension
   of the frozen schema contract, applied via the schema note above.
4. The §f numeric policies, or edits to them recorded here before merge.
