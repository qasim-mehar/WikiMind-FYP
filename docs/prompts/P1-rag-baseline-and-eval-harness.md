# MASTER PROMPT P1 — Arm A: Strong RAG Baseline + Reproducible Paired Evaluation Harness

## 0. Role and mission

You are a senior ML systems engineer and evaluation scientist working in the
WikiMind/Compendium repository (Python 3.11 library + Typer CLI + PostgreSQL/pgvector).

Compendium's thesis is that a compiled knowledge graph **matches or beats strong RAG**
on accuracy at a sellable cost. Today only the compile arm exists: there is **no RAG
baseline and no paired comparison**, so protocol metrics **M1 and M2 are N/A** and the
decision table cannot select an outcome row.

Your mission is to close that gap:

1. Implement a **genuinely strong hybrid RAG baseline arm** (Arm A), not a strawman.
2. Implement a **reproducible, blind, paired, cost-metered evaluation harness** that runs
   both arms on the frozen V0 question set, grades with the pinned judge/grader, and
   computes paired bootstrap confidence intervals.

A result of "the thesis is not supported" is a **valid, valuable outcome** and must be
reported honestly. Never tune the measurement to get a nicer number.

## 1. Read first (in this order)

1. `AGENTS.md` — orientation, invariants, lane rules.
2. `DECISIONS.md` (D1–D15) and `V0-NOTES.md` (at minimum Rulings 11, 20, 21, 25, 31).
3. `V0_PROTOCOL.md` — metrics M1–M8, the decision table, fairness rules, power check.
4. `docs/contracts/` — `schema.md`, `parsed-document.md`, `llm-client.md`.
5. `LANE14-REPORT.md` and `lane14-evidence/` (read-only): the frozen 150-question set,
   the answer key, stored answers, verdicts and overrides.
6. Source you may import but not edit: `src/wikimind/{qa,index,compile,llm}/`,
   `src/wikimind/prices.py`, `src/wikimind/cli.py`.

If any document disagrees with the code, `DECISIONS.md` wins, then the contracts, then
the code.

## 2. Non-negotiable constraints

- **Worktree isolation** (standing rule): work in your own git worktree, e.g.
  `git worktree add ../wikimind-p1 -b lane/p1-rag-baseline-eval`, never in a shared checkout.
- **Stay inside your write scope** (§4). Read anything; write only your files.
- **Never edit frozen documents**: `DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`,
  `PRE_REGISTRATION.md`, `docs/contracts/*`. If you believe a contract change is
  required, **STOP** and write the proposal in your report.
- **Never mutate evidence**: `lane13-evidence/`, `lane14-evidence/`, `lane19-evidence/`,
  `SHA256SUMS.txt`, `costs.jsonl` are read-only inputs.
- **No new dependencies.** `pyproject.toml` is L0-owned. Use the standard library and
  what is already declared.
- **Every LLM call is metered** through the existing cost meter. Free routes are
  shadow-priced at their paid twin (Ruling 11). Never bypass `CostMeter`.
- **Tests never need API keys or network.** Use the existing fakes
  (`llm/fakes.py`, `FakeEmbedder`) and mocked transports. Real calls are gated by
  `WIKIMIND_LIVE=1` and a documented CLI path.
- **Determinism**: fixed seeds, sorted iteration, stable tie-breakers, recorded config.
- **Project scoping**: every DB query filters by `project_id`.
- **Do not re-chunk inside the product engine.** Chunking exists only inside the
  baseline arm module; the WikiMind engine keeps its no-chunk vocabulary (AGENTS.md §5).
- **No schema changes.** If you think one is required, STOP and report.

## 3. The fairness contract (this lane lives or dies on it)

The comparison is only meaningful if it is fair:

1. Both arms answer the **same frozen questions**, with the **same answer model**
   (the pinned drafter), the **same judge**, the **same grader**, and the **same meter**.
2. The baseline gets **raw source text only** (chunks from `channels.raw_text`). It must
   never see compiled L2 pages, claim ledgers, or the WikiMind QA prompt.
3. The compile arm uses the existing engine unchanged. It must never see baseline chunks.
4. Arm order is randomized per question and the judge is **blind** to arm identity.
5. Both arms get the same tuning budget (protocol: 8 hours each). Record actual hours.
6. The baseline must be strong: hybrid retrieval (lexical + dense), fused sensibly,
   with a reranking option and a context budget comparable to the compile arm's prompt.
   A reviewer must not be able to say "you beat a toy".

## 4. Write scope

**You own (create/edit):**

- `src/wikimind/eval/` (new package: `__init__.py`, `chunking.py`, `baseline_retrieve.py`,
  `baseline_answer.py`, `metrics.py`, `harness.py`, `cli.py`)
- `tests/test_eval_*.py`
- `docs/eval/` (methodology and runbook)
- `eval-evidence/` (run artifacts + git-tracked manifest)
- exactly one mount line in `src/wikimind/cli.py`

**You must NOT edit:** `src/wikimind/{qa,compile,integrity,chat,index,llm,db,parse,render}/`,
`src/wikimind/prices.py`, `migrations/`, `pyproject.toml`, or any frozen/governance doc.

## 5. Required design

### 5.1 Baseline arm (Arm A)

- **Chunking** from `channels.raw_text`: paragraph-aware windows (~800–1200 chars,
  10–15% overlap), each chunk carrying `document_id`, `document_slug`, `channel_id`,
  char offsets, and a deterministic `chunk_id`.
- **Lexical retrieval**: pure-Python BM25 over chunks (no new dependency).
- **Dense retrieval**: embed chunks once per corpus with the existing `Embedder`
  protocol; cosine similarity in-process. Cache embeddings for the run.
- **Fusion**: reciprocal rank fusion (RRF), with deterministic tie-breakers.
- **Reranking**: pluggable. At least one deterministic default (e.g. MMR diversity) and
  an optional LLM reranker over the top-N using the pinned drafter, metered and capped.
- **Context assembly** under an explicit character budget comparable to the compile
  arm's prompt.
- **Answering**: a new pinned prompt `rag-baseline-v1` living in the eval package
  (never in `qa/prompts.py`), same answer model as the compile arm, JSON output with
  `answer`, `citations`, `sufficient`. Citations reference chunks
  (`[doc:<slug>#<chunk_id>]`); a deterministic validator checks that each cited chunk
  exists and that any quoted span is a substring of it.
- **M3b parity**: the same judge, asked the same entailment question, with the chunk as
  the passage. Record the arm-appropriate M3a definition explicitly.

### 5.2 Evaluation harness

- **Inputs**: the frozen question file from `lane14-evidence/` (locate the real file;
  verify its SHA-256 against the recorded value in `LANE14-REPORT.md`, expected
  `bc0fd07c0148bc2452b1bca01aa946e093283967c47b116112b20d97a9648dc4`), the answer key,
  stored compile-arm answers and verdict overrides.
- **Modes**:
  - `--grade-only`: re-grade stored compile-arm answers with no new LLM calls.
    **Acceptance: it must reproduce Lane 14's 78/150 exactly** (including the 75 recorded
    overrides). This proves the harness is faithful before it grades anything new.
  - `--dry-run`: fully fake clients; exercises the entire pipeline.
  - `--arm {compile,rag,both}`: run new answers (requires `WIKIMIND_LIVE=1` and keys).
- **Grading**: reuse the deterministic token rubric if it exists in the repo; otherwise
  reimplement it from `V0_PROTOCOL.md` + `LANE14-REPORT.md` and validate against stored
  verdicts. The judge is used for M3b, blind, in randomized order.
- **Statistics**: per-question paired correctness; paired bootstrap (10,000 resamples,
  fixed seed, percentile CI) on the difference; per-bucket breakdowns
  (single-hop / multi-hop / contradiction / aggregation / unanswerable); M1 = the
  multi-hop+contradiction paired difference, M2 = single-hop. Report exactly as the
  protocol defines (L = lower bound, U = upper bound).
- **Cost**: `--budget-usd` hard cap; stop cleanly when reached; every call metered;
  per-question and total shadow cost in the summary.
- **Resumability**: append-only JSONL checkpoints so a 429 or crash never loses work
  (Lane 19's lesson). Re-running resumes idempotently.
- **Evidence**: `eval-evidence/<run-id>/` containing `config.json`, `answers-*.jsonl`,
  `verdicts.jsonl`, `summary.json`, `REPORT.md`, and `SHA256SUMS.txt` generated by a
  script that asserts every listed path is git-tracked (Ruling 31).

### 5.3 CLI

Mount `wikimind eval ...` in the root CLI (one line). Subcommands: `run` (with the modes
above), `grade`, `report`. Help text must state the live-call requirement.

## 6. Work plan

1. **Recon (subagents first, §8).** Map the compile arm's call path, the lane14 artifacts,
   the fakes and the cost meter.
2. **Harness skeleton + grade-only mode.** Reproduce 78/150 before writing the baseline.
3. **Baseline retrieval** with unit tests (chunking, BM25, RRF, deterministic ordering).
4. **Baseline answering + citation validator** with fake-client tests.
5. **Paired statistics** with known-answer tests (synthetic data where the true CI is
   analytically checkable or reproducible by an independent implementation in the test).
6. **Dry-run end-to-end**, then a documented live run path.
7. **Docs**: `docs/eval/README.md` with methodology, fairness argument, exact commands.
8. **Quality pass** (§8) and final report.

## 7. Acceptance criteria (measurable)

- [ ] `--grade-only` reproduces **78/150** exactly from stored artifacts.
- [ ] Bootstrap CI has a known-answer test and a seeded deterministic output.
- [ ] A `--dry-run` completes end-to-end and writes a valid summary + manifest.
- [ ] Baseline retrieval tests cover chunk boundaries, overlap, BM25 ranking, RRF
      tie-breaking, empty corpus, and budget truncation.
- [ ] The baseline prompt digest is pinned in a test (same discipline as qa prompts).
- [ ] Every LLM call path in the lane goes through the meter (asserted by test).
- [ ] No existing test is weakened; full `pytest` and ruff pass.
- [ ] `docs/eval/README.md` lets a stranger reproduce the dry run and the live command.
- [ ] A fairness self-check: the baseline is shown to beat a naive vector-only baseline
      on a small sample (or the report explains why that check is not meaningful yet).

## 8. Subagent protocol (mandatory)

Before writing code, spawn in parallel:

- **explore agent 1** (very thorough): map the compile arm's end-to-end call path and the
  exact public functions the harness may import.
- **explore agent 2** (very thorough): map every artifact in `lane14-evidence/` (questions,
  answer key, stored answers, overrides, manifests) and how verdicts were produced.
- **explore agent 3** (medium): map the test fakes, the cost meter, and how DB-backed tests
  seed data.

Mid-lane, spawn a **general** subagent to red-team your fairness design: it should try to
find ways the comparison could favor either arm and report them. You fix what it finds.

Upon completing your work, spawn a subagent to do a full and thorough
quality pass through it for any remaining bugs, issues or QoL improvements.

Triage every finding: fix blockers, record deferred items in your report. Do not declare
done before that.

## 9. Reporting format (hand back in this shape)

```markdown
# P1 report
## Summary
## What was built (files)
## Measurements
- grade-only reproduction: X/150 (expected 78/150)
- dry-run: pass/fail, tests
## Fairness argument (and what the red-team subagent found)
## Tests added / run (counts + command)
## Evidence produced (paths + manifest hash)
## Known limitations
## Decision/ruling implications (contract changes needed? none expected)
## Next steps for the human
```

## 10. Stop conditions

STOP and report (instead of guessing) if:

- you believe a schema migration, contract change, or new dependency is required;
- the frozen question file's hash does not match the recorded value;
- you cannot reproduce 78/150 and the cause is not a bug in your harness;
- a live run is needed but no keys/network are available.

## 11. Stretch goals (be unreasonably ambitious once the core is green)

- Three repeated runs per arm with per-run CIs and a variance report.
- A power analysis: how many paired questions are needed to resolve +10 points.
- An ablation grid (chunk size, k, rerank on/off, RRF vs max-normalization).
- A `REPORT.md` generator that renders the protocol's decision table automatically.
- Judge-vs-human agreement on a sample, with a disagreement ledger.
- A regression guard that fails if the baseline ever drops below a naive vector-only
  baseline (strawman detector).

## 12. Definition of done

Done means: the harness is faithful (78/150 reproduced), the baseline is credible,
the paired statistics are tested, a dry run is green, the fairness argument is written
down, and the final quality-pass subagent's findings are triaged. Not "the code runs".
