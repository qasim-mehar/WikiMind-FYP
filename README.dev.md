# WikiMind developer guide

WikiMind (product concept: Compendium) compiles source documents into a
persistent, versioned, source-tracked knowledge graph in Postgres. Stage 1 is
a Python library, a Typer CLI, and Postgres. The product surface has no web UI,
auth, or graph view (D14); local-only developer interfaces exist in
`src/wikimind/webapp/` (FastAPI) and `web/` (Next.js workspace demo), neither
with auth (D15).

`DECISIONS.md` is the governing decision log. `PROJECT.md` and
`V0_PROTOCOL.md` are read-only governance; `docs/contracts/schema.md` is the
database contract. Do not edit any of those files from a lane branch.

## Prerequisites

- CPython **3.11.x** (`pyproject.toml` pins `>=3.11,<3.12`; 3.12+ shifts the
  pinned golden digests).
- A local PostgreSQL server on `localhost:5432` with pgvector installed
  (see <https://github.com/pgvector/pgvector> for platform packages). The local
  dev target is PostgreSQL 18; the schema supports 14+, and CI/Docker use
  `pgvector/pgvector:pg16`.
- Docker is not required for local development; an optional local/demo Docker
  stack for the web prototype lives in `compose.yaml` + `docker/README.md`
  (Lane 21). CI runs Postgres in a GitHub service container.
- Role `wikimind` (non-superuser, with `CREATEDB`). Because the role cannot
  run `CREATE EXTENSION`, a template database `wikimind_template` (owner
  `wikimind`, `vector` installed, `IS_TEMPLATE`) carries the extension:
  every WikiMind database — `wikimind_l0` and the per-session test databases
  — is created `WITH TEMPLATE wikimind_template`. `000_enable_vector.sql`
  keeps `CREATE EXTENSION IF NOT EXISTS vector` as a no-op safeguard, and CI
  (GitHub's `pgvector/pgvector:pg16` service, superuser role) has no template
  and falls back to a plain `CREATE DATABASE`.
- On Windows, invoke the interpreter explicitly; shell activation is not
  required and should not be assumed by scripts.

## Setup

The venv must be Python 3.11.x: 3.12+ Neumaier summation shifts FakeEmbedder
pinned digests by 1 ULP (observed on 3.13 by Lane 4).

```powershell
git fetch origin
git worktree add ..\WikiMind-L0 -b lane/0-trunk origin/main
cd ..\WikiMind-L0
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Create the target database if it does not exist, then create the gitignored
`.env` in the worktree root:

```dotenv
WIKIMIND_DB=postgresql://USER:PASSWORD@localhost:5432/wikimind_l0
GEMINI_API_KEY=
OPENROUTER_API_KEY=
WIKIMIND_GROBID_URL=
```

Never commit `.env`, print a DSN, or paste credentials into a report. The
config loader reads `WIKIMIND_DB`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, and
`WIKIMIND_GROBID_URL` from the environment; existing environment variables win
over `.env`. `wikimind.config.redact()` is available for diagnostic messages.

## Database workflow

```powershell
.\.venv\Scripts\wikimind.exe db migrate
.\.venv\Scripts\wikimind.exe db check
```

- `db migrate` applies `migrations/NNN_name.sql` in filename order. Each file
  and its `schema_migrations` row commit atomically. Re-running verifies every
  recorded SHA-256; a changed file exits 2.
- `db check` exits 0 when clean, 1 for warnings, and 2 for errors. It verifies
  `project_id NOT NULL`, migration hashes, orphan rows, edge provenance, enum
  domains, and 384-dimensional embeddings.
- `db reset --confirm` rebuilds the target database. When the
  `wikimind_template` database exists (local), it drops the target and
  recreates it `WITH TEMPLATE wikimind_template` before re-applying
  migrations; otherwise (CI) it drops and recreates the `public` schema.
  It is intentionally destructive and requires the flag. It refuses to touch
  `postgres` or the template itself.
- `db` commands resolve `migrations/` from the checkout. Use
  `--migrations-dir PATH` when running from a wheel install or relocated
  checkout.

Always scope queries and writes by `project_id`. Take the single-writer lock
with `wikimind.db.with_writer_lock(project_id)` before mutating a project.

## Tests

```powershell
$env:WIKIMIND_DB = "postgresql://USER:PASSWORD@localhost:5432/wikimind_l0"
.\.venv\Scripts\python.exe -m pytest
```

`tests/conftest.py` creates `wikimind_test_<pid>` (plus a suffix for
per-test databases), applies migrations to the session database, and drops the
databases on teardown. If `WIKIMIND_DB` is unset or unreachable, DB tests are
skipped, so the suite is green without a database. Tests never require API keys
or network access. `WIKIMIND_DB` must name a role with `CREATEDB`.

Run lint and tests before handing a lane back:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pytest
```

## Local web interface prototype (Lane 17; extended by CRM-1)

A small, **local-only** browser surface for exploring a compiled wiki. It is a
prototype, not the Stage 1 product interface: **no auth, no multi-user support**,
and it binds to `127.0.0.1` by default. Do not expose it to a network. It reuses
the existing compile and QA pipelines unchanged; it adds no build toolchain
(server-rendered HTML plus a little plain JavaScript).

Setup against a fresh sandbox database (never the live corpus):

```powershell
# Create an empty database from wikimind_template, then:
$env:WIKIMIND_DB = "postgresql://USER:PASSWORD@localhost:5432/wikimind_l17_sandbox"
.\.venv\Scripts\wikimind.exe db migrate
.\.venv\Scripts\wikimind.exe db check
.\.venv\Scripts\wikimind.exe project create webapp-sandbox

$env:WIKIMIND_WEB_DB = $env:WIKIMIND_DB
$env:WIKIMIND_WEB_PROJECT = "webapp-sandbox"
$env:WIKIMIND_LIVE = "1"          # required for real, metered model calls
.\.venv\Scripts\python.exe -m wikimind.webapp
```

Open <http://127.0.0.1:8000>. The alternative uvicorn target is
`wikimind.webapp.app:app`. FastAPI and uvicorn are declared in the `dev` extra.

Environment (all optional except the DSN): `WIKIMIND_WEB_DB` (sandbox DSN, falls
back to `WIKIMIND_DB`), `WIKIMIND_WEB_PROJECT` (default `webapp-sandbox`),
`WIKIMIND_WEB_COSTS_PATH` (default `data/webapp/costs.jsonl`, an isolated
shadow-cost ledger), `WIKIMIND_WEB_UPLOAD_DIR` (default
`data/webapp/uploads`), `WIKIMIND_WEB_HOST`/`WIKIMIND_WEB_PORT` (loopback and
`8000` by default), `WIKIMIND_WEB_EMBEDDER` (`local` or `fake`), and
`WIKIMIND_LIVE`. The app refuses to start if the configured database name is
`wikimind_live_l3`, and a non-loopback bind requires `WIKIMIND_WEB_PUBLIC=1`.

The pages:

- **Home** (`/`) and **documents** (`/documents`) — the sandbox corpus with each
  document's title, canonical slug, claim count, SHA-256 prefix, parser, and
  source path. It reads only claim counts; raw source text is never shown.
- **Add** (`/add`) — upload a source (base64 JSON from plain JS) or select a
  file already in the upload directory. The file is saved as a new immutable
  copy, registered under the project writer lock, and compiled through the
  existing five-stage pipeline. A job page polls `/add/<id>/progress` and shows
  the parse → register → analyze → write → judge → commit stage log, then the
  shadow cost and claim count.
- **Ask** (`/ask`) — asks one question through the existing QA pipeline. Every
  citation is a link to `/claims/<uuid>`, which shows the underlying claim, its
  anchor quote, trust status, and source document. When the composer sets
  `sufficient: false`, the page says **Evidence insufficient** and shows the
  relevant claims; it is not rendered as an error and nothing is fabricated.
- **CRM-1 JSON endpoints** (no HTML page of their own) — `/conversations`
  (create/list/read), `/conversations/{id}/messages` (multi-turn ask),
  `/conversations/{id}/proposals` and `/proposals/{id}/decide` (gated G1/G2
  crystallisation), plus `/api/corpus`, `/api/documents`, and
  `/api/claims/{id}` for the Next.js demo.

Tests use FastAPI `TestClient` with an injected fake repository, asker, and
ingestor, so they need no database, keys, or network:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_webapp.py tests/test_webapp_chat.py
```

### Next.js workspace demo (`web/`)

A separate, local-only Next.js 16 / React 19 UI over the same FastAPI service.
It is a developer demo, not the Stage 1 product interface and not the legacy
prototype. In engine mode (the default) it calls `src/wikimind/webapp/` at
`http://127.0.0.1:8000`; set `WIKIMIND_WEB_MODE=demo` for offline demo data and
`WIKIMIND_ENGINE_URL` to point elsewhere. Its pages are `/` (ask), `/explore`,
`/library`, `/files`, and `/history`; conversations live in `localStorage`.

```powershell
cd web
npm install
npm run dev        # http://localhost:3000
npm test           # node test runner, no Python needed
```

## Worktree protocol

| Lane | Worktree | Branch | Owns |
| --- | --- | --- | --- |
| L0 trunk | `..\WikiMind-L0` | `lane/0-trunk` | pyproject, schema, DB, CI, dev docs |
| L1 parse | `..\WikiMind-L1` | `lane/1-parse` | `src/wikimind/parse/` |
| L2 models | `..\WikiMind-L2` | `lane/2-models` | `src/wikimind/llm/` |
| L3 compile | `..\WikiMind-L3` | `lane/3-compile` | `src/wikimind/compile/` |
| L4 index | `..\WikiMind-L4` | `lane/4-index` | `src/wikimind/index/` |
| L5 versions | `..\WikiMind-L5` | `lane/5-versions` | `src/wikimind/render/` |

This table is historical: the actual build extended the plan (`integrity/`
landed with L8; lanes 18, 19 and 21 plus CRM-1 are merged, while Lane 20
remains unmerged after its gate FAIL). `AGENTS.md` §7/§10 is the current lane
record; `docs/lanes/PLAN.md` keeps the original plan.

Rules for every lane:

- Stay inside your owned files. Read anything, write only your lane's files.
- Do not edit another lane's files, especially `pyproject.toml`; L0 declares
  all dependencies for the project.
- Use your own database (`wikimind_l0` for L0; test databases are per-session).
  Never point a test at another lane's database.
- Make small present-tense commits, for example `db: add migration runner`.
- Never force-push or rewrite published history. The agent may commit and push
  lane branches (Ruling 28(1)); merges into main and pushes of main are human
  actions.
- If blocked for about 30 minutes, commit WIP, report `BLOCKED`, and stop.

## Merge ritual (human)

1. Start from an up-to-date `main` and merge `lane/0-trunk` first. This lands
   the single `pyproject.toml`, migrations, and root CLI/scaffolding.
2. Merge the area lanes (`lane/1-parse`, `lane/2-models`, then later lanes).
   Their `<area>/cli.py` sub-apps mount automatically through the static
   import list in `src/wikimind/cli.py`.
3. From the merged worktree, reinstall and verify:

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   .\.venv\Scripts\wikimind.exe db migrate
   .\.venv\Scripts\wikimind.exe db check
   .\.venv\Scripts\python.exe -m pytest
   .\.venv\Scripts\python.exe -m ruff check .
   ```

4. Resolve conflicts in favour of the schema contract and decision log. Run
   the checks again after every resolution. Do not amend or force-push a shared
   branch.
5. CI runs ruff in its own job and pytest against a
   `pgvector/pgvector:pg16` service with `WIKIMIND_DB` set. Embedder tests
   inject a fake model and `sentence-transformers` is imported lazily, so torch
   is not installed in CI.

## Lane map and gates

`docs/lanes/PLAN.md` contains the condensed lane table and the two internal
build gates. Gate A is the foundation gate; Gate B is the engine gate described
there (its original L4=serve / L5=integrity split is historical). Neither gate
replaces the later evaluation in `V0_PROTOCOL.md` (D14).

## Troubleshooting

- **`vector` extension unavailable or permission denied**: locally, create
  databases from `wikimind_template` (the migration's `CREATE EXTENSION` is
  then a no-op). On a fresh server without the template, install pgvector and
  have an admin create the template database once:
  `CREATE DATABASE wikimind_template IS_TEMPLATE;` then
  `CREATE EXTENSION vector;` inside it, as the superuser.
- **`db check` says a migration is not applied**: run `db migrate`. A hash
  mismatch is an error, not a prompt to edit `schema_migrations`.
- **Migration hash mismatch after switching worktrees on Windows**: migration
  files must retain LF endings. Set repo-local `git config core.autocrlf false`
  before re-checking out the worktree, or add a `.gitattributes` rule such as
  `migrations/*.sql text eol=lf`.
- **Tests skipped**: `WIKIMIND_DB` is unset or unreachable, or the role lacks
  `CREATEDB`.
- **ImportError during root CLI startup**: this is expected for an area whose
  lane has not merged yet; the remaining areas still mount.
