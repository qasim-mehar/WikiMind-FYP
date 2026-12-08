# CRM-1 final verification report (P8)

- **Date:** 2026-12-08
- **Lane / worktree:** `lane/crm1-verify` at `../WikiMind-CRM8`
  (created per the P8 prompt `08-final-verification.md` — an untracked
  campaign file in the sibling `WikiMind-FYP` checkout, not tracked in
  this tree — with the base deviation in §1).
- **Verified tree:** local `main` at
  `aba57a681a5c01481081f1afb7a6d52304d3b8c7`
  ("fix(crm1): correct multiturn harness hygiene and seed provenance").
- **Contract:** `docs/design/crm1-contract.md` v1 (frozen, adopted by D15);
  `DECISIONS.md` D15; AGENTS.md §10–§11.
- **Out of scope honoured:** no new features, no bug fixes (none were
  needed), no live-corpus DBs, no live LLM calls. Tests/smokes are
  keyless and offline except the local Next.js dev server smoke (§5).

## 1. Base provenance — one deviation that changes what "merged" means

The P8 prompt says to branch from `origin/main`. At verification time:

| Ref | SHA | Contains CRM-1 Wave 2 (P5/P6/P7)? |
| --- | --- | --- |
| `origin/main` | `2bd75cd` ("web: track Next.js generated agent rules") | **No** — predates every CRM-1 commit except the pre-existing web work |
| local `main` | `aba57a6` | **Yes** — 21 commits ahead of `origin/main` |

Local merge commits plus the post-merge hygiene fix present in the
verified tree (`aba57a6` is a non-merge fix commit, single parent
`fb24899`):

| Lane | Merge commit |
| --- | --- |
| P5 API (`lane/crm1-api`) | `98f1de6` |
| P6 CLI (`lane/crm1-cli`) | `4721a3d` |
| P7 memory (`lane/crm1-memory`) | `fb24899` |
| P4 eval hygiene + seed provenance (post-merge fix) | `aba57a6` |
| (earlier) P0–P4 | `1644fda`, `8c3b776`, `c89c797`, `a6daeba`, `d080f2e` |

Remote lane branches at verification time: only `origin/lane/crm1-eval`
and `origin/lane/crm1-memory` exist; the P0/P1/P2/P3/P5/P6 lane branches
are not pushed, and the local `main` tip is not pushed (`origin/main`
remains stale at `2bd75cd`). Merges into `main` and pushes of `main`
are human actions (Ruling 28), so this verification branched from local
`main` (`aba57a6`) instead of `origin/main`. Verifying `origin/main`
would have verified a tree with no CRM-1 code and produced a false
result. **Consequence:** every PASS below is a statement about the
local `aba57a6` tree. It is not evidence about `origin/main` until a
human pushes.

Environment: Python 3.11.18 (`.venv` via `uv`, editable install of this
worktree; platform line in log 05), PostgreSQL 18.6 + pgvector on
`localhost:54322`, template DB `wikimind_template` present (server
version and database listing: log 15, captured during remediation).
Sandbox DBs used: `wikimind_crm8_sandbox` (created fresh with
`createdb -T wikimind_template`; log 03 shows it unmigrated, then
migrations 000–005 applied) plus throwaway `wikimind_crm8_mt` /
`wikimind_crm8_smoke` (created from the template and dropped by the
scripts). `wikimind_live_l3` was never connected to and appears in no
script except to exclude it; log 15's `pg_database` listing contains no
such database (only `postgres`, `template0/1`, `wikimind_template`,
pre-existing `wikimind_crm6`, and `wikimind_crm8_sandbox`).

## 2. Results table (every gate, verbatim commands)

Raw logs for each row are under `/tmp/opencode/crm8-verify/` (local,
not tracked); the report quotes the decision-relevant lines.

| # | Gate | Command (cwd = worktree root unless noted) | Exit | Key output |
| --- | --- | --- | ---: | --- |
| 1 | ruff check | `.venv/bin/python -m ruff check .` | 0 | `All checks passed!` |
| 2 | ruff format | `.venv/bin/python -m ruff format --check .` | 0 | `242 files already formatted` |
| 3 | db migrate (fresh sandbox) | `.venv/bin/wikimind db migrate --dsn postgresql://wikimind@localhost:54322/wikimind_crm8_sandbox` | 0 | `applied 000_enable_vector.sql` … `applied 005_conversations.sql` |
| 4 | db migrate (re-run) | same | 0 | `database is up to date` |
| 5 | db check | `.venv/bin/wikimind db check --dsn …/wikimind_crm8_sandbox` | 0 | `pgvector 0.8.1` / `ok: database invariants hold` |
| 6 | Multi-turn harness gate | `WIKIMIND_DB=…/wikimind_crm8_sandbox .venv/bin/python -m pytest tests/test_chat_multiturn_eval.py -v -o addopts=` | 0 | `48 passed in 6.39s` (per-case `PASSED` lines in log 05; `-o addopts=` overrides the config's `-q` so per-case lines are kept) |
| 7 | Multi-turn aggregate metrics | `WIKIMIND_DB=postgresql://wikimind@localhost:54322/wikimind_crm8_sandbox .venv/bin/python /tmp/opencode/crm8-verify/aggregate_multiturn.py` (harness's own `aggregate_metrics()` over all fixtures, throwaway DB) | 0 | §3 below; `hard_gate_failures: []` |
| 8 | Full pytest (DB) | `WIKIMIND_DB=…/wikimind_crm8_sandbox` (keys unset) `.venv/bin/python -m pytest` | 0 | `768 passed in 38.03s` |
| 9 | Full pytest (no DB) | `env -u WIKIMIND_DB -u GEMINI_API_KEY -u OPENROUTER_API_KEY .venv/bin/python -m pytest` | 0 | `500 passed, 268 skipped in 23.06s` |

Gates 8–9 were run as plain `pytest` exactly as printed; their logs
carry no session header because `pyproject.toml` sets
`addopts = "-q"`, which applies to both runs (gate 6 overrides it only
to preserve per-case lines).
| 10 | pip check (CI parity) | `uv pip check --python .venv/bin/python` | 0 | `Checked 49 packages … All installed packages are compatible` (`python -m pip` is absent in a uv venv; CI uses pip) |
| 11 | CLI two-turn smoke | `env -u GEMINI_API_KEY -u OPENROUTER_API_KEY -u WIKIMIND_DB .venv/bin/python /tmp/opencode/crm8-verify/smoke_cli.py` | 0 | §4 |
| 12 | FastAPI two-turn smoke | `env -u GEMINI_API_KEY -u OPENROUTER_API_KEY -u WIKIMIND_DB .venv/bin/python /tmp/opencode/crm8-verify/smoke_webapi.py` | 0 | §4 |
| 13 | Web unit tests (demo labelling) | `npm --prefix web test` | 0 | `tests 29 / pass 29 / fail 0` |
| 14 | Next.js HTTP two-turn smoke | `.venv/bin/python /tmp/opencode/crm8-verify/smoke_next.py` against `next dev -p 3108` | 0 | §4 |

Arithmetic cross-check: gate 9 (500 passed + 268 skipped = 768) and
gate 8 (768 passed) enumerate the same 768 tests; the 268 no-DB skips
are exactly the DB-dependent tests that pass with `WIKIMIND_DB` set.
No test was deselected in either run.

Model pins were not touched by any CRM-1 lane and are unchanged
(`src/wikimind/prices.py`: drafter `gemini-3.1-flash-lite`, judge
`nvidia/nemotron-3-ultra-550b-a55b:free` shadow-priced at its paid
twin, embedder `BAAI/bge-small-en-v1.5`); the judge-family guard test
is part of the 768 (gate 8).

## 3. Multi-turn aggregate metrics vs contract budgets

Aggregate source: `aggregate_metrics()` /
`hard_gate_failures()` in `tests/test_chat_multiturn_eval.py` over all
33 golden fixtures (73 turns), fakes only (scripted drafter/embedder,
seeded throwaway projects; no live model). This proves routing,
rewrite plumbing, tier derivation, citation verification and metering
hygiene — **not** live-LLM rewrite quality (see §6).

| Metric | Measured | Basis | Contract expectation | Result |
| --- | --- | --- | --- | --- |
| Cases passed | 33/33 | fixture cases | all pass (xfails listed if any) | **PASS** (0 xfail fixtures) |
| Resolution accuracy | 1.0 | 24/24 resolved-followup opportunities | reported w/ denominator; no fake-mode threshold claimed | **REPORTED** |
| Tier accuracy | 1.0 | 73/73 tier opportunities | reported w/ denominator | **REPORTED** |
| Tier honesty | 1.0 | 14/14 honesty opportunities (C/meta/clarify zero-citation + zero shaped refs) | §c.4 purity | **PASS** |
| Citation precision | 1.0 | 63 allowed / 63 total citations | no vacuous pass (`None` if none cited) | **PASS** |
| Fabricated refs | 0 | suite-wide count | `== 0` hard gate (§c.4) | **PASS** |
| Ledger events / turn | mean 3.137, max 4 | `cost_units_*` (meter events) | per-fixture §f bounds (standalone ≤4, meta ≤2, followup ≤6 incl. retries/hub; clarify ≤2 by tier bound) enforced per turn by the harness; all 33 cases pass those assertions | **PASS** |
| Embed calls / turn | mean 1.808, max 2 | embedder invocations | meta/clarify turns bill **0** embeds (§f), asserted per turn in fixtures | **PASS** (per-turn) |
| Shadow $ / turn | 0.0 mean | fake/local price rows | §f gate $0.02/query binds live runs only (§f, P4 README) | **N/A in fake mode** — live $ gate unmeasured (§6) |

Per-class results (cases passed / total, turns):

| Class | Cases | Turns |
| --- | --- | --- |
| anaphora | 5/5 | 14 |
| ellipsis | 3/3 | 6 |
| compare-previous | 4/4 | 12 |
| topic-shift-isolation | 3/3 | 8 |
| meta-summarise | 4/4 | 10 |
| generic-tier-c | 4/4 | 5 |
| mixed-tier-b | 4/4 | 4 |
| archived-carry-over-drop | 3/3 | 6 |
| ambiguous-clarify | 3/3 | 8 |

Deferred coverage carried over from P4 (unchanged, recorded not
hidden): summary-only history (the §b.4 synthetic-marker gate) and
conversations long enough to trigger G1 (`qa.summarise`, 20-turn
threshold) have no golden fixtures. G1/G2/G3 behaviour is covered by
the P7 unit/integration tests inside the 768, not by this harness.

## 4. Manual smokes (disclosed fakes; no live-model claim)

A live subprocess CLI smoke is impossible under the keyless/offline
law: `src/wikimind/qa/cli.py` constructs `GeminiClient` +
`SentenceTransformerEmbedder` directly, and a compiled live corpus is
out of scope. The smokes below therefore drive the **real entry
points** (Typer root app, FastAPI app, Next.js server) with scripted
fakes at the model/store seams — the same wiring the lanes' own
Ruling-23 tests use. Per smoke: CLI = throwaway DB with fake models;
FastAPI = fake in-memory store + fake asker (HTTP layer only, no DB);
Next.js = demo engine over HTTP (no DB). They prove the merged
surfaces end-to-end except the live model providers. Transcripts in
§4.1–§4.2 are abridged to decision-relevant lines (full output in
logs 09/10); §4.3 is quoted from log 13.

### 4.1 CLI two-turn follow-up (real `wikimind` Typer app, fake models, throwaway DB)

```text
== TURN 1 exit: 0
STDERR: conversation: 97990feb-396b-461e-ae59-b2f1fecd0ece
answer:   The Transformer uses attention [c-1913206568a1].
sufficient: true
tier:     A — Grounded
citations:
  [c-1913206568a1] attn-crm6-fixture — The Transformer uses attention.
shadow:   $0.000000000000 (3 ledger events)
== TURN 2 (follow-up) exit: 0
answer:   The Transformer uses attention [c-1913206568a1].
sufficient: true
tier:     A — Grounded
shadow:   $0.000000000000 (4 ledger events)
== SHOW exit: 0
[1 user] What architecture does the Transformer use?
[2 assistant (tier: A — Grounded)] The Transformer uses attention [c-1913206568a1].
[3 user] What are its limitations?
[4 assistant (tier: A — Grounded)] The Transformer uses attention [c-1913206568a1].
SMOKE_CLI_PASS conversation=97990feb-… messages=4 rewrite_calls=1 rewrite_saw_turn1=True
```

The turn-2 `qa.rewrite` call's prompt contained turn 1 (asserted in
the script), messages persisted as seqs 1–4 in one conversation, and
`conversations show` renders tiers from stored rows.

### 4.2 FastAPI webapp two-turn (real app + TestClient, fake store/asker)

```text
CREATE /conversations -> 2a42ac23-… status: active summary: None
TURN1 POST messages -> 201   tier: A | tier_label: Grounded | seqs: 1 2 | citations: 1
TURN2 POST messages -> 201   tier: A | tier_label: Grounded | seqs: 3 4
GET /conversations/{id} -> messages seqs: [1, 2, 3, 4] roles: ['user','assistant','user','assistant']
SMOKE_WEBAPI_PASS … messages=4 tier=A label=Grounded
```

This proves the §d.1 HTTP layer (create → two `messages` posts →
read-back). The fake asker bypasses `answer_turn`; the real engine
path is proven by §4.1 and gate 6/7. The §d.1 error table
(400/404/409/502/503) is covered by `tests/test_webapp_chat.py`
inside the 768.

### 4.3 Next.js demo `/api/ask` two-turn (real dev server, demo engine)

```text
TURN1 status: 200 | mode: demo | tier: None | tierLabel: None | turnKind: standalone | citations: 3 | sufficient: True
TURN2 status: 200 | mode: demo | tier: None | tierLabel: None | turnKind: followup | historyExpanded: True | citations: 3
TURN2 standaloneQuestion: What are its limitations? — about Attention Is All You Need
GET / (AskWorkspace route; no /ask page route exists) status: 200
SMOKE_NEXT_PASS mode=demo tier=null tierLabel=null turn2=followup historyExpanded=True citations>0
```

Demo labelling is honest end-to-end over HTTP: demo answers carry
`diagnostics.mode="demo"` with `tier`/`tierLabel` null (never
relabeled as engine tiers, §e), and the follow-up resolves with
history sent for that conversation (`historyExpanded=true`, 3
citations). The no-history control (a bare follow-up finds no
evidence on its own) is pinned by the npm unit tests (gate 13),
not by this smoke, which sends history only on turn 2.
Environment note (logs 12, 12b, 12-next-dev3): the first dev-server
attempt, while `node_modules` was a symlink being reorganized, hit
Turbopack's "Could not find the Next.js package" plus repeated
ENOENT `build-manifest.json` errors — Next lists several possible
causes (including a broken symlink) without diagnosing one, and no
HTTP 500 response is preserved in the kept logs. An immediate
retry then failed `EADDRINUSE :::3108` because the first server was
still holding the port. After `npm ci` in `web/` (52 packages,
exit 0) and a fresh server start, the smoke above passed — an
environment fix, no code change. `npm test` is 29/29 pass on the
real install (log 11b; log 11 was the symlinked-install run, same
result). The dev server was stopped after the smoke; no `web/`
files were modified (`git status` clean outside this report).

## 5. Independent quality pass

A fresh read-only subagent audited this report against the raw logs
in `/tmp/opencode/crm8-verify/` (P8 §7). Verdict on the first write:
**NOT-READY to commit as-is** — 1 BLOCKER, 2 MAJOR, 6 MINOR — with
the explicit concurrence that every numeric gate result was
supported by its log (no fabricated count, exit code, duration,
metric or smoke value) and that code on local `main` is READY.

Findings and remediation (all report-only; no code changed):

| ID | Finding | Remediation in this revision |
| --- | --- | --- |
| BLOCKER-1 | §5 was a placeholder while §7 asserted READY | This section filled; §7 verdict now follows the completed pass |
| MAJOR-1 | §4.3 claimed an HTTP 500 / symlink diagnosis the kept logs do not prove; omitted the `EADDRINUSE` retry | Narrative rewritten to log 12/12b/12-next-dev3 exactly (Turbopack package-resolution + ENOENT errors during `node_modules` reorganization, possible causes listed by Next, no preserved 500; retry `EADDRINUSE`; `npm ci` then clean start) |
| MAJOR-2 | Gate commands not all verbatim/runnable as printed (gate 6 `-v` vs `-q` addopts; gate 7 missing env; gates 8/9 header absence unexplained; gate 11 ellipsised) | Gate 6 re-run with `-v -o addopts=` (48 passed in 6.39s, per-case lines kept in log 05); gate 7 env prefix added; gates 8/9 annotated with the `addopts="-q"` explanation; gate 11 env list expanded |
| MINOR-1 | §4 intro claimed all smokes ran against DBs | Qualified per smoke (CLI throwaway DB; FastAPI fake in-memory store; Next demo engine) |
| MINOR-2 | §4.1/§4.2 transcripts abridged without labelling | Blocks labelled abridged; full output remains in logs 09/10 |
| MINOR-3 | PG version / database listing / live-DB absence had no log | Log 15 captured (`PostgreSQL 18.6 …`, `pg_database` listing); §1 cites it |
| MINOR-4 | §3 omitted the clarify ≤2 ledger tier bound | Bound added to the ledger row |
| MINOR-5 | "Resolves only because history was sent" exceeded the smoke (no control) | Counterfactual attributed to the gate-13 unit tests |
| MINOR-6 | Dead in-repo prompt citation; `aba57a6` in a "merge commits" table; "`main` not pushed" wording | Prompt cited as untracked sibling-checkout file; table retitled; push wording corrected |

Auditor-confirmed correct (no change needed): gates 1–5, 10, 13
outputs/exit codes; counts and durations for gates 6/8/9 including
the 500+268=768 reconciliation; every §3 aggregate value,
denominator and per-class row against log 06; budget interpretation
(fake-mode $0 disclosure, live-only $0.02 gate, resolution/tier as
REPORTED); smoke values and fake disclosures; base provenance
SHAs, 21-commit divergence and remote-branch claims; model pins
unchanged; frozen documents untouched; no secrets in the report.

After these corrections the report is READY to commit. The §7
verdict is unchanged in substance: code READY locally, publication
and live evaluation NOT READY / NOT DONE.

## 6. What is *not* verified (read before citing this report)

1. **Live-model behaviour.** No live LLM/embedder call was made.
   Rewrite quality, qa-v1 compose quality, and the §f/D11 live cost
   gate ($0.02/query, target $0.01) are unmeasured. Fake-mode shadow
   dollars are $0 by construction; the operative fake-mode gate is
   ledger events/turn (§3).
2. **Live corpus.** No compiled wiki was queried. Retrieval quality
   against `v0-fixtures` and the full two-arm evaluation under
   `V0_PROTOCOL.md` (D14) remain ahead.
3. **Remote `main`.** `origin/main` does not contain CRM-1 (§1).
   CI on the remote has therefore not run this tree.
4. **Browser rendering of the Next.js workspace.** The HTTP/API
   layer was smoked; no browser click-through was performed. The
   FastAPI HTML `/ask` page is untouched by CRM-1 (§d.1) and is
   covered at the TestClient layer only.
5. **G1-triggering length conversations and summary-only history**
   in the golden harness (§3, deferred from P4).

## 7. Readiness verdict

- **Code on local `main` (`aba57a6`): READY.** All 14 gates pass;
  the multi-turn hard gate (fabricated refs = 0) holds; both
  Python surfaces persist and render two-turn conversations
  correctly; the Next.js demo layer labels itself honestly.
  No code fixes were required in this lane.
- **Publication: NOT READY until a human pushes.** Push local
  `main` (21 commits) — and, if per-lane remote branches are
  still wanted, `lane/crm1-{contract,db,qa,web,api,cli}` — then
  confirm remote CI (`ruff`, `pytest` with pgvector service,
  `pytest-no-db`) goes green on the pushed tree. That CI run is
  the remote counterpart of gates 1/2/6/8/9/10 here.
- **Live evaluation: NOT DONE by design.** A live multi-turn run
  (real drafter/embedder, metered, against a sandbox-compiled
  wiki) is the next measurement step, under D14/V0_PROTOCOL
  discipline — it is not implied by any number in §3.
