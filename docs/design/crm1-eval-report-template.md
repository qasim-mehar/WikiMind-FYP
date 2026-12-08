# CRM-1 multi-turn evaluation report — TEMPLATE

> Fill one copy per run (e.g. `crm1-eval-YYYY-MM-DD.md` in the evidence
> location chosen for that run). Mirror of `LANE14-REPORT.md` discipline:
> every number carries a denominator, every listed path is git-tracked,
> nothing is summarised from memory — paste command output.
>
> Metric source of truth: `aggregate_metrics()` in
> `tests/test_chat_multiturn_eval.py` (keys are named verbatim below).

## 1. Pinned base and scope

- Pinned run base: `<full SHA>` (P0 contract freeze + P1 store + P2 engine
  commits named here).
- Branch/worktree: `<lane/crm1-...>` at `<path>`.
- Harness: `tests/test_chat_multiturn_eval.py` +
  `tests/golden/multiturn/` (`<n>` fixtures; count from
  `test_fixture_set_shape_and_coverage` output, never hardcode here).
- Fixture manifest: `tests/golden/multiturn/SHA256SUMS.txt`
  (SHA256 of the manifest file itself: `<digest>` — record it like
  LANE14-REPORT §9; regenerated via `make_manifest.py`, Ruling 31).
- Engine mode: fakes only (scripted drafter/embedder, seeded throwaway
  projects). No live LLM run is implied by this report; live scoring, if
  any, is reported separately in §9 with its env flag named.

## 2. Corpus proof (seeded, throwaway — no live DB touched)

| Table | Rows seeded | Notes |
| --- | ---: | --- |
| projects | `<n>` | one per fixture run |
| documents / claims | `<n>` | from fixture `seed_claims` |
| conversations / messages | `<n>` | written by `answer_turn` via the store |

- DSN source: template-spawned test DB only; the live corpus DB name must
  NOT appear in this report.
- `wikimind db check` on the test DB: `<exit code + output lines>`.

## 3. Run and cost

- Command(s), verbatim:
  ```sh
  <e.g. .venv/bin/python -m pytest tests/test_chat_multiturn_eval.py -q>
  ```
- Cases run / passed / xfailed(strict, listed) / skipped (no-DB):
  `<n>/<n>/<n>/<n>`.
- Wall time: `<seconds>`.
- Cost (fakes; shadow only): mean `shadow_cost_usd_per_turn_mean` =
  `<value>`; mean `cost_units_per_turn_mean` (ledger events/turn) =
  `<value>`. Per-turn contract budget: gate $0.02/query shadow (§f).
  Fake-mode dollars are $0 by construction (fake/local price rows), so
  in fake mode the operative gate is ledger events per turn against the
  §f kind bounds; the dollar gate binds only live runs (§9).

## 4. Metrics (aggregate_metrics keys, denominators shown)

| Metric | Value | Basis |
| --- | --- | --- |
| Resolution accuracy (`resolution_accuracy`) | `<0.xxxx>` | `<correct>/<resolution_opportunities>` resolved-followup turns only (standalone/meta/clarify echoes excluded) |
| Tier accuracy (`tier_accuracy`) | `<0.xxxx>` | `<correct>/<tier_opportunities>` turns |
| Citation precision (`citation_precision`) | `<0.xxxx or None>` | `citations_allowed/citations_total`; `None` means nothing was cited (no vacuous pass) |
| Fabricated refs (`fabricated_refs`) | `<int>` | hard gate, must be 0 |
| Tier honesty (`tier_honesty`) | `<0.xxxx>` | honest zero-citation turns / `tier_honesty_opportunities` (C/meta/clarify turns with zero citations AND zero shaped refs) |
| Cost / turn | `<value>` | `cost_units_per_turn_mean` ledger events |

Per-class table (`per_class` bucket: cases / passed / turns):

| Class | Cases | Passed | Turns |
| --- | ---: | ---: | ---: |
| anaphora | | | |
| ellipsis | | | |
| compare-previous | | | |
| topic-shift-isolation | | | |
| meta-summarise | | | |
| generic-tier-c | | | |
| mixed-tier-b | | | |
| archived-carry-over-drop | | | |
| ambiguous-clarify | | | |

## 5. Threshold table

| Gate | Rule (contract) | Measured | Result |
| --- | --- | --- | --- |
| Fabricated citations | `fabricated_refs == 0` (§c.4, P4 hard gate) | `<int>` | **PASS/FAIL** |
| Zero-citation tier purity | C/meta/clarify: 0 citations, 0 shaped refs (§c.4) | tier honesty `<value>` | **PASS/FAIL** |
| Meta/clarify embed spend | 0 embed calls (§f) | max observed `<n>` | **PASS/FAIL** |
| Per-turn cost budget | ≤ kind bound ledger events (§f) | mean/max `<values>` | **PASS/FAIL** |
| Resolution accuracy | reported with denominator; no threshold claimed for fakes | `<value>` | **REPORTED** |
| Tier accuracy | reported with denominator; no threshold claimed for fakes | `<value>` | **REPORTED** |

Decision rule: a fake-mode run selects no WIN/PARITY/PIVOT row — it is
directional plumbing evidence only (routing, retrieval hygiene, tiers,
verification, metering). Threshold decisions need a live run (§9).

## 6. Per-case results

Paste the pytest `-v` per-case lines (PASS/XFAIL/SKIP per fixture id).
Every `xfail(strict)` case must name its fixture `xfail_reason` here with
an issue reference; a strict XPASS is a suite failure by design and must
be recorded as a deviation, never silently unmarked in the report.

## 7. Deviations

- `<every deviation from P4 prompt, contract, or gates, with the ruling
  or decision that authorises it>`

## 8. Evidence manifest

- `tests/golden/multiturn/SHA256SUMS.txt` (CRLF) — regenerate with
  `python tests/golden/multiturn/make_manifest.py` after staging.
- Gate C (Ruling 31): generator asserts every listed path is git-tracked
  (`git ls-files`) before writing.
- Run artifacts (if any beyond fixtures): `<paths + digests>`.

## 9. Live-run appendix (only if a live run happened)

- Env flag used (`WIKIMIND_LIVE=1`?), exact model pins (`prices.py`
  values verbatim), spend ledger path, run windows (start/stop per
  window), attempt histogram per turn, and the exact commands.
- Cost in two views (Ruling 30 discipline): graded total + per-turn mean,
  and all-inclusive real spend, with any anomaly spend and its cap named.
  Without this section filled, all §4 numbers are fake-mode plumbing
  evidence only (routing, retrieval, tiers, verification, metering) —
  never live rewrite-quality evidence.

## 10. STOP

Merging lanes and any threshold decisions are human actions. No engine
fixes belong in an eval lane; failures are filed as fixture
`xfail_reason` notes or deviations above.
