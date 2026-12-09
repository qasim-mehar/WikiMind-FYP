# MASTER PROMPT P12 — Read API & Node-Card Projection (`serve/`): The Missing Stage-1 Interface

**Wave:** 2 (run after P1 and P4 merge; uses the retrieval fusion and owns the root CLI mount this wave)
**Write scope:** `src/wikimind/serve/` (new package), `tests/test_serve_*.py`, `docs/serve/`, one mount line in `src/wikimind/cli.py`.

## 0. Role and mission

You are a senior API engineer in WikiMind/Compendium. `PROJECT.md` §10.2 specifies progressive disclosure: read a cheap projection first, then full bodies only for selected nodes. Today the read surface is scattered across `qa/` (answer path), `chat/` (conversations) and ad-hoc CLI commands; `src/wikimind/serve/` — the query/read/export surface that the lane plan assigns to L4 and that an agent or future UI would consume — has never existed. Your mission: build it as a small, read-only, project-scoped library + CLI with a real node-card projection and node-level OKF export. No web UI (out of Stage-1 scope).

## 1. Read first

`AGENTS.md` · `DECISIONS.md` (D2, D3, D6, D10, D14) · `V0-NOTES.md` (Ruling 14, Ruling 31) · `docs/contracts/schema.md` · `PROJECT.md` §8 and §10.2 · `src/wikimind/index/retrieve.py` (read) · `src/wikimind/render/versions.py` (read) · `src/wikimind/chat/okf_export.py` (read, do not edit) · `src/wikimind/qa/pipeline.py` (read; do not import private helpers).

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p12-serve-read-api`).
- Do **not** edit `qa/`, `compile/`, `integrity/`, `chat/`, `index/`, `llm/`, `render/`, `db/`, `parse/`, `migrations/`, `prices.py`, `pyproject.toml`, or frozen docs.
- Root `cli.py`: only the mount line(s) for the new sub-app.
- **Read-only**: no INSERT/UPDATE/DELETE anywhere in `serve/` (enforced by a test).
- Project scoping on every query; all SQL parameterized.
- No new dependencies. Tests need no keys/network; DB tests use existing fixtures and skip cleanly.

## 3. Required design

### 3.1 Library (`serve/`)

- `resolve_project(ref)` → project id/name (reuse an existing helper by import if public; do not copy-paste a third implementation without a reason).
- `project_overview(conn, project_id)` → counts by node type/status, document count, claim count, edge count, last activity. Cheap, indexed queries only.
- `node_card(conn, project_id, slug)` → the progressive-disclosure unit:
  `slug`, `node_type`, `status`, `title` (derived), `description` (derived, ≤160 chars), `claim_count`, `top_claims` (k snippets ordered by retrieval score), `source_documents` (slugs + sha256 prefix), `trust` (derived; reuse P10's `trust_tier` if it has merged, otherwise compute a minimal documented subset and say so), `current_version`, `updated_at`.
  Note: the `nodes` table has no `title`/`description` columns even though `PROJECT.md` invariant 2 requires them. Derive them deterministically from the node's claims rather than changing the schema; document the derivation and the future schema option.
- `node_page(conn, project_id, slug, *, include_claims=True, include_edges=True, limit=...)` → rendered current version + claims + typed edges with provenance, paginated.
- `claim_detail(conn, project_id, claim_id)` → text, anchor quote, document, channel, trust/status.
- `list_nodes(conn, project_id, *, type=None, status=None, limit, offset)` → stable ordering.
- `export_node_okf(conn, project_id, slug)` → one OKF concept file string using the conventions of `chat/okf_export.py` (do not edit that module; import its public helpers if any, otherwise keep the format logic minimal and pinned with `OKF_SPEC_VERSION`).
- Every function validates the project exists and never crosses projects (test with two projects).

### 3.2 CLI

- Mount `wikimind read ...`: `overview`, `card <slug>`, `page <slug>`, `claim <id>`, `list [--type] [--status]`, `export-okf <slug> --out PATH`.
- `--json` on every command with stable shapes (typed via dataclasses / pydantic).
- Exit codes: 0 ok, 1 not found, 2 usage.

### 3.3 Docs

`docs/serve/README.md`: the read model, card field definitions, progressive-disclosure rationale, pagination, and what is deliberately not here (no writes, no web UI, no auth).

## 4. Acceptance criteria

- [ ] A test proves `serve/` issues no write statements (e.g. run against a read-only transaction or wrap `cursor.execute` and reject non-SELECT/ WITH).
- [ ] Cross-project isolation test (two projects, same slug, no leakage).
- [ ] Node card fields are deterministic and tested on a seeded graph.
- [ ] Description derivation is documented and ≤160 chars (test with a long claim set).
- [ ] Pagination is stable and deterministic under ties.
- [ ] OKF node export parses as frontmatter + body and contains no `verified`/confidence float.
- [ ] CLI integration test drives the Typer entry point against a template DB (Ruling 23).
- [ ] Full `pytest` + ruff pass.

## 5. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (very thorough) to map the schema's read paths and existing project-resolution helpers; **explore agent 2** (thorough) to map retrieval hits and how QA selects entry nodes; **explore agent 3** (medium) to audit `chat/okf_export.py` and the OKF conventions it already uses. Mid-lane, spawn a **general** subagent to attack the read API for write paths, cross-project leaks and N+1 queries. Upon completing your work, spawn a subagent to do a full and thorough quality pass through it for any remaining bugs, issues or QoL improvements. Triage every finding.

## 6. Reporting format

Summary · files · API surface (function → shape) · query plan/performance notes · tests · limitations · decision/ruling implications · next steps.

## 7. Stop conditions

STOP if a schema column is required, if a public helper must be copied because none exists and duplication would violate a contract, or if the OKF contract in `crm1-contract.md` constrains node export in a way that needs an amendment.
