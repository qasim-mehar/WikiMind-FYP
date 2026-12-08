# P4 — Multi-turn evaluation harness

- **Order:** Wave 1 · run in PARALLEL with P1, P2, P3
- **Depends on:** P0 merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

---

## P4 — Multi-turn evaluation harness (Wave 1)

```text
WORKTREE: git worktree add ../WikiMind-CRM4 -b lane/crm1-eval origin/main && cd ../WikiMind-CRM4

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §b/§c/§f (turn contract, tiers, budgets)
- V0_PROTOCOL.md (frozen — mirror its metric discipline, do not edit), lane13-evidence/ + lane14-evidence/ layouts, LANE14-REPORT.md (scoring/report conventions)
- src/wikimind/qa/ fakes usage in tests (FakeEmbedder/fake drafter patterns), AGENTS.md §10 verify commands

2. MISSION
Build the multi-turn golden set + harness that gates CRM-1: scripted conversations scored for resolution, citation integrity, tier honesty, and cost.
OUT OF SCOPE: engine changes (report gaps, never fix engine code in this lane), editing V0_PROTOCOL or lane13/14 evidence, live LLM runs by default (fakes only; live behind explicit env flag like WIKIMIND_LIVE).

3. LAW COMPLIANCE
- Legal sources only for any real-corpus fixtures (Semantic Scholar/arXiv/Retraction Watch per AGENTS).
- Evidence manifests (SHA256SUMS, CRLF) follow Ruling 31 if you produce an evidence dir.
- Harness must be deterministic with fakes: no network/keys in CI path.

4. FILE PLAN
CREATE tests/golden/multiturn/ (>=24 conversation fixtures: anaphora, ellipsis, compare-previous, topic-shift isolation, meta-summarise, generic tier-C, mixed tier-B, archived-claim carry-over-drop, ambiguous->clarify; each fixture: turns[], expected_rewritten[], expected_tier, allowed/forbidden citation refs, max_cost_units)
CREATE tests/test_chat_multiturn_eval.py (runs fixtures through answer_turn with fakes; emits per-case PASS/FAIL + aggregate metrics: resolution accuracy, citation precision, fabricated-ref count target 0, tier accuracy, cost/turn)
CREATE docs/design/crm1-eval-report-template.md (report shape mirroring LANE14-REPORT.md)
Do NOT modify engine code; if the harness exposes engine bugs, encode them as xfail(strict) with issue notes in the fixture.

5. TEST PLAN (you ARE the test plan — pin these behaviours)
- All fixture classes above; summary assertion: fabricated_refs == 0 across the whole set (hard gate)
- Isolation case proves conversation B never sees conversation A terms
- Cost case: meta turns bill zero retrieval embeddings

6. GREEN GATES (pre-commit)
- .venv python -m pytest tests/test_chat_multiturn_eval.py -q (xfails documented, zero unexpected failures)
- .venv python -m ruff check . && ruff format --check .

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: fixture coverage vs contract §c tier rules, false-confidence risks (fixtures that pass for wrong reasons), determinism, manifest correctness. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(eval): add multi-turn golden harness with citation-integrity gate
```

---
