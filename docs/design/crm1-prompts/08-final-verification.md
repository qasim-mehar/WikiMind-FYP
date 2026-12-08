# Final verification

- **Order:** LAST · paste alone after every lane is merged
- **Depends on:** P5 + P6 + P7 merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

---

## Final verification (paste LAST, alone, after all lanes merged to main)

```text
WORKTREE: git worktree add ../WikiMind-CRM8 -b lane/crm1-verify origin/main && cd ../WikiMind-CRM8

1. CONTEXT ANCHORS
- docs/design/crm1-contract.md + docs/design/crm1-master-prompts.md (this campaign), AGENTS.md §10–§11, DECISIONS.md D15 (as landed)

2. MISSION
Prove the merged CRM-1 system end-to-end and report readiness honestly.
OUT OF SCOPE: new features, fixing bugs beyond trivial test/config issues (file BLOCKED report with failing cases instead), live-corpus DBs.

3. LAW COMPLIANCE
- Sandbox DB only (never wikimind_live_l3); tests keyless/offline; every gate from AGENTS.md §10.

4. FILE PLAN
CREATE docs/design/crm1-verification-report.md (results table: each gate, command, exit code, key output lines)
No code changes expected; any fix = separate one-line commit named fix(crm1): ... and noted in the report.

5. TEST PLAN
- db migrate + db check on a fresh sandbox DB from template
- Full pytest (DB) and no-DB subset; ruff check + format --check
- Multi-turn golden harness (P4) aggregate metrics vs contract budgets
- Manual smoke: CLI two-turn follow-up + web /ask two-turn flow (demo labelling honest)

6. GREEN GATES (pre-commit)
- All commands above; record exact outputs in the report.

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent to audit the report against raw command outputs (no trust-me summaries). BLOCKER/MAJOR/MINOR.

8. REMEDIATE + COMMIT
crm1(verify): record CRM-1 merged verification report
```
