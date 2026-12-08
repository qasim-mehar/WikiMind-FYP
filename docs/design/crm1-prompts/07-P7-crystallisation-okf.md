# P7 — Crystallisation: brief, promotion gates, OKF export

- **Order:** Wave 2 · run in PARALLEL with P5, P6
- **Depends on:** P0 + all Wave 1 lanes merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

---

## P7 — Crystallisation: brief, promotion gates, OKF export (Wave 2)

```text
WORKTREE: git worktree add ../WikiMind-CRM7 -b lane/crm1-memory origin/main && cd ../WikiMind-CRM7

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md §b/§f + CRM-1 tiers/gates G1–G3; PROJECT.md §7 memory graph + §10.2 steps 8–9 + §10.5 compaction
- DECISIONS.md D3 (ledger), D5 (replay/regeneration/tombstone), D9 (proposals never hold lock)
- src/wikimind/chat/store.py, src/wikimind/compile/ (synthesis node + ledger write paths — reuse, do not fork), src/wikimind/render/versions.py (append-only versions R14)
- OKF SPEC.md §4.1/§5/§11 (signals-not-scores, generated vs verified, permissive conformance) — isolate ALL OKF format code in your one export module per PROJECT.md §3

2. MISSION
Ship the compounding loop: living brief per conversation, G1 summary compaction into a memory node, G2 file-to-synthesis through the proposal path, and OKF brief export.
OUT OF SCOPE: auto-promotion without confirmation, setting verified anywhere, new node types/edge types, touching compile pipeline internals.

3. LAW COMPLIANCE
- G1/G2 are dry-run-first with preview; G2 proposals never hold the writer lock (D9); approval applies + bumps version (existing machinery).
- Memory nodes may have empty sources (invariant exception) but MUST link their source conversation/messages; synthesis nodes cite real claims only.
- OKF export: record signals (sources consulted, usage, timestamps), derive tiers consumer-side, NEVER emit a stored confidence float; generated.by=wikimind-chat/<model>; verified only if a human verified upstream.
- Compaction summarises; it never deletes messages (audit preserved, watermark advances).

4. FILE PLAN
CREATE src/wikimind/chat/brief.py (ConversationBrief dataclass + update_brief per turn: question/findings/contradictions/gaps/sources)
CREATE src/wikimind/chat/promote.py (propose_summary (G1), propose_synthesis (G2) returning proposal/diff objects; apply-on-approval entry points)
CREATE src/wikimind/chat/okf_export.py (conversation brief -> OKF bundle dir: index.md/log.md/concept .md files; the ONLY okf-aware module)
TESTS: tests/test_chat_brief.py, tests/test_chat_promote.py, tests/test_chat_okf_export.py
CONSUME-ONLY: store/compile/render APIs. Modify nothing else without noting it as a cross-lane request in your report.

5. TEST PLAN
- Brief grows correctly turn-over-turn; contradiction between turns appears under contradictions, not overwritten (L4)
- G1: summary proposed at threshold, messages intact after apply, watermark == summary_through_seq
- G2: synthesis proposal cites only verified claim ids from the conversation; apply creates node + new version via existing paths; lock released while pending (assert via fake lock)
- OKF: exported bundle passes a conformance check mirroring SPEC §11 (type present, reserved names, unknown keys tolerated); no confidence float anywhere in frontmatter; generated/verified actors correct
- Negative: promotion of a general-tier-only conversation refuses to mint factual claims (epistemic honesty)

6. GREEN GATES (pre-commit)
- .venv python -m pytest tests/test_chat_brief.py tests/test_chat_promote.py tests/test_chat_okf_export.py -q
- .venv python -m ruff check . && ruff format --check .

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: lock discipline (D9), verified-setting paths (must be none), OKF conformance + float leakage, watermark/data-loss edges, proposal rebase behaviour. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(memory): add living brief, gated promotion, and OKF conversation export
```

---
