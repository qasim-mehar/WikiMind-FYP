# P3 — Web UI: real transcript chat + demo stopgap

- **Order:** Wave 1 · run in PARALLEL with P1, P2, P4
- **Depends on:** P0 merged
- **Paste as:** first message of a NEW conversation in its own worktree (see prompt).
- **Campaign index:** [README.md](README.md) · combined source: [../crm1-master-prompts.md](../crm1-master-prompts.md)

---

## P3 — Web UI: real transcript chat + demo stopgap (Wave 1)

```text
WORKTREE: git worktree add ../WikiMind-CRM3 -b lane/crm1-web origin/main && cd ../WikiMind-CRM3/web

1. CONTEXT ANCHORS
- web/AGENTS.md (Next.js version warnings — read node_modules/next/dist/docs guides for touched APIs FIRST)
- docs/design/crm1-contract.md §d/§e (HTTP + TS types — FROZEN shapes)
- web/src/lib/types.ts, components/providers.tsx, components/ask/ask-workspace.tsx, app/api/ask/route.ts, lib/server/store.ts, lib/use-corpus.ts, globals.css (token system)
- web/README.md (demo-vs-engine section — you are shrinking that gap, not hiding it)

2. MISSION
Turn single-pair Threads into persistent multi-turn Conversations in the UI, and make the demo engine history-aware as the stopgap until P5 API lands.
OUT OF SCOPE: Python engine changes, real-engine wiring beyond the contract endpoints, auth, new pages beyond chat/history adjustments, restyling tokens.

3. LAW COMPLIANCE
- Design tokens only from globals.css @theme; transform/opacity motion + prefers-reduced-motion; :focus-visible on every control (existing web law).
- Never fabricate citations in demo mode: demo answers are labelled demo; tier badges (Grounded/General/Insufficient) rendered from server fields, never inferred client-side.
- localStorage migration is additive: v1 threads convert to 2-message conversations, nothing dropped silently.

4. FILE PLAN
MODIFY web/src/lib/types.ts (Conversation/Message/ChatTurnResult mirroring contract §e; keep Thread as deprecated alias during migration)
MODIFY web/src/components/providers.tsx (appendMessage(conversationId,msg) replaces addThread-as-new-conversation; v1->v2 storage migration THREADS_KEY bump)
MODIFY web/src/components/ask/ask-workspace.tsx (render full transcript, per-turn badges + citation chips, Memory panel stub bound to brief, composer appends to ACTIVE conversation)
MODIFY web/src/components/ask/composer.tsx ONLY if props need conversation context
MODIFY web/src/app/api/ask/route.ts + web/src/lib/server/store.ts (demo ask(question, history): expand follow-up terms from prior turns' entities/citations before scoring; label mode:"demo" honestly)
MODIFY web/src/app/history/page.tsx + lib/group-threads.ts (group conversations, not pairs)
TESTS: web/src/lib/server/store.test.ts or existing test setup if present (otherwise add node:test-compatible unit tests for migration + history-aware scoring); manual route checks per web/README
Do NOT touch src/wikimind/**.

5. TEST PLAN
- Migration fixture: seeded v1 localStorage payload -> loads as conversations with user+assistant messages intact
- Follow-up fixture (demo): Q1 about Transformer -> follow-up "What are its limitations?" returns cited claims (history expansion), where bare-question scoring returned none
- Transcript: two submits render 4 bubbles in one conversation; starting a new conversation does not leak prior context into demo scoring
- Badges: sufficient=false renders insufficiency card; general-tier (when API provides) renders distinct label with no citation list
- Responsive/a11y sweep: <1024px drawer, focus-visible, reduced-motion (manual checklist in PR.)

6. GREEN GATES (pre-commit)
- npm run build (in web/) must pass; npx tsc --noEmit
- Demo unit tests green; manual: /ask two-turn demo flow on npm run dev

7. INDEPENDENT QUALITY PASS
Spawn a fresh read-only subagent. Check: context-loss bugs (any path still creating a new thread per submit), migration data loss, hydration/localStorage edge cases, token/focus/reduced-motion compliance, demo honesty labelling. BLOCKER/MAJOR/MINOR, no subagent edits.

8. REMEDIATE + COMMIT
crm1(web): make chat multi-turn with conversation migration and history-aware demo
```

---
