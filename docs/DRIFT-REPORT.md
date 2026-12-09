# Documentation drift report (P8)

- **Scope:** `AGENTS.md`, `README.md`, `README.dev.md`.
- **Checkout:** `/home/qasim/Projects/WikiMind-FYP`, branch `lane/p9-validation-kit`.
- **Audited commit:** `baf4f7a` (`git rev-parse --short HEAD`), which was also `main`
  and `origin/main` at audit time.
- **Date:** 2026-12-09.
- **Method:** three parallel explore audits (AGENTS.md claim-by-claim; the two
  READMEs; lane history) plus direct re-runs of every command quoted below.
  No frozen document was edited.
- **Verdicts:** **TRUE** = verified as written; **STALE** = was true, no longer
  is; **WRONG** = contradicted by the tree; **UNVERIFIABLE** = cannot be
  confirmed from this checkout.

## 1. Test-count facts

| Claim in docs | Verdict | Evidence | Change |
| --- | --- | --- | --- |
| AGENTS §7: "57 test files" | **STALE** | `find tests -name 'test_*.py' \| wc -l` → `67` | Now 67. |
| AGENTS §7: "536 DB tests; no-DB: 371 passed + 165 skipped" | **STALE** | `.venv/bin/python -m pytest --collect-only -p no:warnings --ignore=tests/test_validation_kit.py` → `771 tests collected in 1.02s` (the ignored file is another lane's untracked work); no-DB run below | Replaced with 771 collected and the no-DB split. |
| No-DB split (tracked tree) | measured | `cd /tmp/opencode && env -u WIKIMIND_DB -u GEMINI_API_KEY -u OPENROUTER_API_KEY /home/qasim/Projects/WikiMind-FYP/.venv/bin/python -m pytest /home/qasim/Projects/WikiMind-FYP/tests --ignore=/home/qasim/Projects/WikiMind-FYP/tests/test_validation_kit.py -o addopts= -p no:cacheprovider --tb=no -p no:warnings` → `503 passed, 268 skipped in 26.53s` | Recorded as 503 passed + 268 skipped. Run outside the checkout and ignoring the untracked P9 test file so only the `baf4f7a` tree is measured. |
| With-DB split | measured elsewhere | A database was not reachable from this checkout (`WIKIMIND_DB` host refused connections), so no DB run was made here. `docs/design/crm1-verification-report.md` records `768 passed in 38.03s` at `aba57a6`. | Cited as historical, attributed to that report. |

Notes on the counts:

- The 268 skips are all `WIKIMIND_DB is not set; DB tests skipped`, so 268 tests are
  DB-dependent and a DB run would collect all 771.
- Running from the repo root with the gitignored local `.env` present gives
  `501 passed, 2 failed, 268 skipped`: `.env` holds real keys and
  `wikimind.config.get_settings()` loads them, so the two `test_missing_key_raises`
  cases fail. CI has no `.env`, so this is an environment artifact, not a suite failure.
- The checkout also carried another lane's untracked `tests/test_validation_kit.py`
  during the audit (20+ cases, growing). Including it gives higher totals (e.g. 525 passed +
  268 skipped). This is exactly why counts here are pinned to `baf4f7a` and to the tracked tree.

## 2. AGENTS.md claims

| # | Claim (before) | Verdict | Evidence | Change |
| --- | --- | --- | --- | --- |
| A1 | §0: `README.md` is the legacy Next.js artifact | **STALE** | `head README.md` describes the Python engine; it was rewritten 2026-11-24 (`git log --oneline -- README.md`) | §0 table rewritten: legacy README is git-history only. |
| A2 | §0: "no `package.json`, no Next.js code here" | **WRONG** | `git ls-files web \| wc -l` → `45`; `web/package.json` is tracked | Says `web/` is a new local demo, not the legacy product. |
| A3 | §1: decision log is "D1–D14" | **STALE** | `grep '^## D' DECISIONS.md` includes `D15` (adopted 2026-12-07) | Now D1–D15. |
| A4 | §1: "Rulings 1–13; Ruling 14 is recorded in code and commit `9b72aba`" | **STALE** | `grep -oE 'Ruling [0-9]+' V0-NOTES.md \| awk '{print $2}' \| sort -nu` → `1 2 3 5 6 ... 28 31 32`; Ruling 14 is at `V0-NOTES.md:177` | Now "Rulings 1–32 plus unnumbered addenda; 29–30 in lane evidence per Ruling 31(4)". |
| A5 | §3: "Future: `serve/` … and `integrity/` (lint/removal/entailment)" | **STALE** | `ls src/wikimind/integrity` exists; `ls src/wikimind/serve` → No such file; entailment judging is `run_judge` in `src/wikimind/compile/stages.py` | `serve/` only; integrity listed as implemented. |
| A6 | §3: "no UI" as a checkout fact | **STALE** (product scope unchanged) | `src/wikimind/webapp/` and `web/` are tracked; D14 keeps the *product* scope UI-free, D15 allows local surfaces | "no product web UI" + local interfaces named. |
| A7 | §5: vocabulary has no conversation terms | **STALE** (gap) | D15 defines conversations/messages/brief/chat proposals; `migrations/005_conversations.sql` | Added Conversation/message, Brief, Chat proposal rows. |
| A8 | §6: decision table stops at D14 | **STALE** | `DECISIONS.md:82` D15 | Added the D15 row. |
| A9 | §6: rulings summary stops at R31 | **STALE** | `V0-NOTES.md:360` Ruling 32 | Added R32. |
| A10 | §7: "Lanes 7–17 have landed" | **STALE** | `git log --oneline --merges` shows merges of lanes 18, 19, 21 and CRM-1 P0–P8 after `c798dda` | Honest-status paragraph rewritten (Lanes 7–21 except L20, plus CRM-1). |
| A11 | §7: `integrity/` includes "entailment sampling" | **WRONG** | `grep -rn "sample\|entail" src/wikimind/integrity/*.py` → no hits; `src/wikimind/integrity/answers.py` only verifies claim existence + `document_slug` | Replaced with the real responsibilities (ledger, provenance, answer citation verification, cost mirror). |
| A12 | §7: "the cost ledger today is `costs.jsonl` on disk, not the `cost_events` table" | **STALE** | `grep -n cost_events src/wikimind/integrity/costs.py` → mirror + importer (`WIKIMIND_COST_DB_MIRROR`); `DbCostSink` itself is still a stub | Nuanced: mirror/importer exist; `costs.jsonl` stays the append-of-record. |
| A13 | §7: `webapp/` is "documents/add/ask pages" | **STALE** | `src/wikimind/webapp/app.py` routes: home, documents, add, ask, claims, `/api/*`, `/conversations*`, `/proposals*` | Added claims page and conversation/proposal endpoints. |
| A14 | §7: migrations list stops at 004 | **STALE** | `ls migrations` → `005_conversations.sql` | Added. |
| A15 | §7: lane plan stops at L17 | **STALE** | Lanes 18–21 and CRM-1 in `git log`; P1–P12 prompts in `docs/prompts/` | Extended and marked L20 unmerged, P1–P12 pending. |
| A16 | §7: `costs.jsonl` "~1,384 events, ≈ $1.50" | **UNVERIFIABLE** | `/costs.jsonl` is gitignored (`cat .gitignore`); the local file had 25 lines / $0.024205 shadow at audit time, but it is not part of the checkout | Removed the count; points at tracked evidence instead. |
| A17 | §8: `cost_events` "Schema exists; app does not write it yet" | **STALE** | `src/wikimind/integrity/costs.py` mirror + `wikimind integrity import-costs` | Corrected. |
| A18 | §8: schema table lacks CRM-1 tables | **STALE** | `migrations/005_conversations.sql`; `docs/contracts/schema.md` CRM-1 amendment | Added one row for `conversations`, `messages`, `chat_proposals`. |
| A19 | §9: query protocol has no CRM-1 note | gap | `src/wikimind/qa/chat.py`, `src/wikimind/chat/`, Ruling 32 | Added one sentence; `qa-v0` stays byte-identical. |
| A20 | §10: "No Docker locally" | **STALE** | `git ls-files Dockerfile compose.yaml docker` → tracked (Lane 21) | Now "optional local/demo Docker stack exists; CI uses a service container". |
| A21 | §10: CLI list lacks `ask`, `chat`, `conversations`, `integrity` | **STALE** | `.venv/bin/wikimind --help` (all four are root commands) | Added. |
| A22 | §10: worktree table stops at L17 | **STALE** | `git branch -a`; lane merges | Rows for L18–L21 and CRM-1 added; table marked historical. |
| A23 | §10: "embedder tests use `pytest.importorskip`" | **WRONG** | `grep -rn importorskip tests/ \| wc -l` → `0`; `src/wikimind/llm/embedder.py` imports lazily and tests inject a fake model | Reworded in AGENTS.md and README.dev.md. |
| A24 | §11: web-UI bullet names only the Lane 17 webapp | **STALE** | `web/` tracked; D15 covers CRM-1 surfaces | Names both local interfaces and D15. |
| A25 | §11: append-only list `events`, `node_versions`, `costs.jsonl` | gap | D15: messages are append-only (`migrations/005_conversations.sql`) | Added `messages`. |
| A26 | §12: "Operational state (as of 2026-11-27)" presented as current | **STALE** | HEAD `baf4f7a` (2026-12-08); 771 collected | Split into a current snapshot (`baf4f7a`) and a clearly labelled historical snapshot (`c798dda`). |
| A27 | §13: reading paths lack chat, web demo, newer evidence | gap | `docs/design/crm1-contract.md`, `web/`, `lane18-evidence/`, `lane19-evidence/` | Added/updated rows. |
| A28 | §14: "legacy Next.js prototype" without distinguishing `web/` | ambiguity | `web/` is Next.js but not the legacy prototype | Clarified in place. |
| A29 | §5 node types: `reference/entity/concept/synthesis/memory` | **WRONG** vs §8/schema | `migrations/001_schema_v1.sql` enum is `citation/entity/concept/synthetic/memory`; `docs/contracts/schema.md` same | Added the conceptual↔DB mapping (`reference`↔`citation`, `synthesis`↔`synthetic`). |
| A30 | §5 "Filtered replay = full rebuild by re-running distillation" | **INCONSISTENT** with D5 | D5: replay is deterministic from stored payloads; re-running the LLM is regeneration | Kept the removal-policy term but added the D5 caveat. |
| A31 | §7 `data/` contents (morning-run logs, Retraction Watch CSV, S2 probe) | **STALE for this checkout** | `data/` is untracked; at audit it held only `data/webapp/{uploads,Public,costs.jsonl}` | Reworded as local/untracked, corpus material may be absent. |
| A32 | §10 CLI list minor omissions (`--force` root option; shared `ask`/`chat` retrieval options) | **STALE** (minor) | `.venv/bin/wikimind --help`; `wikimind ask --help` | Added one summary line. |

## 3. README.md claims

| # | Claim | Verdict | Evidence | Change |
| --- | --- | --- | --- | --- |
| R1 | Clone URL `github.com/qasim-mehar/WikiMind-FYP` | **TRUE** | `git remote -v` | None. |
| R2 | CPython 3.11.x specifically | **TRUE** | `pyproject.toml:11` `requires-python = ">=3.11,<3.12"` | None. |
| R3 | "PostgreSQL 18 with pgvector" as a hard prerequisite | **UNVERIFIABLE** | `docs/contracts/schema.md:10` says Postgres 14+; CI and Docker use `pgvector/pgvector:pg16`; the local target is 18 | Reworded: local target 18, schema 14+, CI/Docker 16. |
| R4 | `.env` keys `WIKIMIND_DB`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | **TRUE** | `src/wikimind/config.py` | Added `WIKIMIND_GROBID_URL` for parity with README.dev. |
| R5 | Quickstart, migrate/check/lint/test commands | **TRUE** | `.venv/bin/wikimind db --help`; `pyproject.toml`; `ci.yml` | None. |
| R6 | DB tests skip cleanly; no keys/network | **TRUE** | `tests/conftest.py:110-118` | None. |
| R7 | `db check` exit codes 0/1/2 | **TRUE** | `src/wikimind/db/checks.py` (`exit_code`) | None. |
| R8 | "Never run `db reset --confirm` against the live corpus" | **TRUE** (advice) | `src/wikimind/db/reset.py` protects only `postgres` and the template | None. |
| R9 | Common commands exist (`project create`, `document add`, `compile`, `index`, `render backfill`, `ask`, `integrity` group) | **TRUE** | `.venv/bin/wikimind --help` and sub-app helps | Extended with `chat`, `conversations`, and the full integrity list. |
| R10 | `add` flow description (preview, `--yes`, no-op re-add, `--force`, `--no-compile`, `--create-project`) | **TRUE** | `src/wikimind/ingest/cli.py`, `flow.py` | None. |
| R11 | Documentation ladder: "DECISIONS.md (D1–D14)" | **STALE** | D15 exists | Now D1–D15. |
| R12 | "There is no web UI, no auth, and no graph view yet" | **STALE** | `src/wikimind/webapp/` and `web/` tracked; no auth is true | Now "no product web UI" + local interfaces named (D14/D15). |
| R13 | Legacy "WikiMind AI" README in git history | **TRUE** | `git show 9e95b51:README.md` (after a blank first line) starts `# WikiMind AI` | None. |
| R14 | Legacy prototype "not present in this checkout" | **TRUE** | No MongoDB code; `web/` is a different, new app | Clarified that `web/` is not the legacy product. |
| R15 | README accounts for all web surfaces | **WRONG** (omission) | `git ls-files web \| wc -l` → `45`; `src/wikimind/webapp/` | Added a local-interfaces paragraph. |

## 4. README.dev.md claims

| # | Claim | Verdict | Evidence | Change |
| --- | --- | --- | --- | --- |
| D1 | "Python 3.11 or newer" | **WRONG** | `pyproject.toml:11` `<3.12`; the same file's setup section says 3.11.x | Now "CPython 3.11.x (pinned `>=3.11,<3.12`)". |
| D2 | "local PostgreSQL 18" | **UNVERIFIABLE** | As R3 | Reworded as local target 18 / schema 14+ / CI-Docker 16. |
| D3 | "Docker is not used locally" | **STALE** | `Dockerfile`, `compose.yaml`, `docker/` tracked (Lane 21) | Now: Docker optional; local/demo stack documented; CI service container unchanged. |
| D4 | Template database workflow and CI fallback | **TRUE** | `tests/conftest.py:88-106`; `src/wikimind/db/reset.py` | None. |
| D5 | `db migrate` atomic per file, hash mismatch exits 2 | **TRUE** | `src/wikimind/db/migrations.py` | None. |
| D6 | `db check` invariants and exit codes | **TRUE** | `src/wikimind/db/checks.py` | None. |
| D7 | `db reset` behaviour | **TRUE** | `src/wikimind/db/reset.py` | None. |
| D8 | Writer lock helper | **TRUE** | `src/wikimind/db/locks.py` | None. |
| D9 | `conftest.py` database lifecycle | **TRUE** | `tests/conftest.py:122-145` | None. |
| D10 | "no web UI, auth, or graph view in this stage" | **STALE** | As R12 | Reworded as product scope + local interfaces. |
| D11 | Webapp is local-only, loopback, no auth | **TRUE** | `src/wikimind/webapp/config.py` | None. |
| D12 | "FastAPI and uvicorn are declared in the `dev` extra" | **TRUE at this commit** | `pyproject.toml:25` | Kept. The Dockerfile and `docker/README.md` still say they are not declared in any extra; those files are outside this docs lane (see §6). |
| D13 | Webapp env vars and guards (`wikimind_live_l3` refusal, `WIKIMIND_WEB_PUBLIC`) | **TRUE** | `src/wikimind/webapp/config.py` | None. |
| D14 | Webapp pages: Documents/Add/Ask only | **STALE** (incomplete) | `src/wikimind/webapp/app.py` has home, claims, JSON APIs, conversations, proposals | Section expanded; heading notes CRM-1. |
| D15 | Webapp tests via `TestClient`, no DB/keys/network | **TRUE** | `tests/test_webapp.py`, `tests/test_webapp_chat.py` | Test command now includes `test_webapp_chat.py`. |
| D16 | Worktree rows "L4 serve" and "L5 integrity" | **STALE** | No `src/wikimind/serve/`; actual L4 was `index/` and L5 `render/`; `integrity/` landed at L8 | Rows reconciled to `lane/4-index` and `lane/5-versions`; table marked historical. |
| D17 | "Do not push lane branches; the human merges locally" | **WRONG** | `V0-NOTES.md` Ruling 28(1): the agent may push lane branches; merges/pushes of main are human | Corrected. |
| D18 | "Embedder tests use `pytest.importorskip`" | **WRONG** | `grep -rn importorskip tests/` → 0 hits | Corrected. |
| D19 | "CI runs ruff and pytest against a pg16 service" | **TRUE** with precision | `ci.yml`: ruff is a separate job; the pytest job has the service | Reworded. |
| D20 | Troubleshooting entries (vector extension, hash mismatch, LF, skipped tests, ImportError) | **TRUE** | Corresponding code/docs cited in §1 | None. |
| D21 | README.dev mentions the Next.js `web/` demo | **WRONG** (omission) | `git ls-files web` → 45 files | Added a `web/` subsection. |

## 5. Lane history

| Lane | Status at audit | Evidence |
| --- | --- | --- |
| L18 runaway guard | merged | merge `2d38518` |
| L19 reasoning | merged | merge `5dc1890` |
| L20 faithfulness | **unmerged** (gate FAIL) | `origin/lane/20-faithfulness` at `00778e7`; `git log --oneline main..origin/lane/20-faithfulness` → 11 commits |
| L21 deploy | merged | merge `c0ae7e0` |
| CRM-1 P0–P8 | merged | `1644fda` … `bbd7665` (D15, Ruling 32) |
| P1–P12 prompt campaign | **not merged into `main`** (in flight) | `docs/prompts/` was untracked at audit; `lane/p*` branches were ancestors of `main` with no lane commits then, but parallel lanes are populating them concurrently — re-check with `git branch --no-merged main` |

The AGENTS.md lane table previously stopped at L17. It now records L18–L21 and CRM-1,
marks L20 UNMERGED, and AGENTS §7 notes that P1–P12 is drafted but not delivered.

## 6. Stale claims noticed outside this lane's write scope (not edited)

| File | Claim | Verdict | Evidence |
| --- | --- | --- | --- |
| `Dockerfile` (comment) | "fastapi and uvicorn … are NOT declared in any pyproject extra" | **STALE** | `pyproject.toml:25` `dev = [..., "fastapi>=0.100", "uvicorn>=0.27"]` |
| `docker/README.md` §6 | same claim | **STALE** | same |
| `docs/lanes/PLAN.md` | L4 = serve, L5 = integrity | **STALE** (historical plan) | `src/wikimind/serve/` absent; actual L4 `index/`, L5 `render/`; AGENTS.md notes the plan is historical |
| `web/README.md` | "The API routes … currently use a deterministic demo adapter" | **STALE** | At `baf4f7a` the Next.js routes default to engine mode (`web/src/lib/server/engine.ts`, `WIKIMIND_WEB_MODE=demo` is the offline fallback) |

These were left untouched: the P8 write scope is `AGENTS.md`, `README.md`,
`README.dev.md`, and this report. They should be fixed by their owning lanes.

## 7. Frozen-document proposals

None required. `docs/contracts/schema.md` already carries the CRM-1 amendment
authorised by D15, and no frozen document was edited: `git diff --name-only`
lists only `AGENTS.md`, `README.md`, `README.dev.md`, and `git status --short`
shows this new untracked report.

## 8. How to keep this fresh

Before editing any count, run these from the repo root at the commit you are
documenting, and put the date + short hash in the doc:

```sh
git rev-parse --short HEAD && git log -1 --format=%cs
git ls-files 'tests/test_*.py' | wc -l                     # tracked test files
.venv/bin/python -m pytest --collect-only -p no:warnings | tail -1   # total cases (clean checkout)
# no-DB split: run outside the checkout so its .env is not loaded, and
# --ignore any untracked test files from concurrent lanes:
cd /tmp/opencode && env -u WIKIMIND_DB -u GEMINI_API_KEY -u OPENROUTER_API_KEY \
  /path/to/repo/.venv/bin/python -m pytest /path/to/repo/tests -o addopts= | tail -1
.venv/bin/wikimind --help                                  # root CLI surface
find src/wikimind -maxdepth 1 -mindepth 1 -type d | sort    # package map
git log --oneline --all --decorate | head -40               # lane history
git branch --no-merged main                                # unmerged lanes
```

Do **not** quote counts from the root `costs.jsonl`: it is gitignored and
differs per checkout. Quote tracked evidence (`lane13-evidence/`,
`lane14-evidence/`, `lane19-costs.jsonl`, `docs/design/crm1-verification-report.md`)
or say nothing.
