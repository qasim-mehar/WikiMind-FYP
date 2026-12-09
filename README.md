# WikiMind / Compendium

WikiMind compiles source documents into a persistent, versioned,
provenance-tracked knowledge graph — the **Wiki**. Questions are answered by
traversing that compiled graph and reading distilled pages, with citations.

**Stage 1 is a Python 3.11 library + Typer CLI + PostgreSQL with pgvector**
(local dev target 18; CI/Docker use 16). The product surface has no web UI, no
auth, and no graph view (D14); local-only developer interfaces exist at
`src/wikimind/webapp/` (FastAPI) and `web/` (Next.js workspace demo), both
without auth (D15). The product is driven through the `wikimind` command and
the library API. Thesis: *compile once; traverse and read forever*.

## Quickstart

Prerequisites: CPython **3.11.x** specifically (3.12+ shifts pinned golden
digests), PostgreSQL with pgvector (local dev target 18; schema supports 14+;
CI/Docker use 16), role `wikimind` with `CREATEDB`, and a
`wikimind_template` database carrying the `vector` extension. On Windows,
invoke the interpreter explicitly.

```powershell
git clone https://github.com/qasim-mehar/WikiMind-FYP.git
cd WikiMind-FYP
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Create a gitignored `.env` in the checkout root (never commit it or print the
DSN):

```dotenv
WIKIMIND_DB=postgresql://USER:PASSWORD@localhost:5432/wikimind_l0
GEMINI_API_KEY=
OPENROUTER_API_KEY=
WIKIMIND_GROBID_URL=
```

Then migrate, verify, and test:

```powershell
.\.venv\Scripts\wikimind.exe db migrate
.\.venv\Scripts\wikimind.exe db check
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pytest
```

Database tests skip cleanly when `WIKIMIND_DB` is unset or unreachable; no API
keys or network are needed. `db check` exits 0 clean / 1 warnings / 2 errors.
Never run `db reset --confirm` against the live corpus database.

Common commands: `wikimind project create`, `wikimind document add`,
`wikimind compile <project>` (requires `WIKIMIND_LIVE=1`), `wikimind index
<project>`, `wikimind render backfill <project>`, `wikimind ask "<question>"`
(add `--conversation <uuid>` to continue a thread, or run `wikimind chat` for a
REPL), `wikimind conversations list|show`, and the `wikimind integrity` group
(`check`, `import-costs`, `verify-answer`, `contradictions`, `remove`, `leaks`,
`verify-ledger`).

For a single-step ingest, use `wikimind add <project> <files...>` (requires
`WIKIMIND_LIVE=1` unless `--no-compile`). It shows extract / estimate / compile stages, prints a
conservative shadow-cost preview before any LLM call, and asks for confirmation;
pass `--yes` for non-interactive runs. Re-adding an already-compiled file is a
no-op — deterministic claim IDs and unit markers prevent duplicate work or
claims. A compile pass brings the whole project up to date (other pending
files are included; already-compiled units are skipped). Pass `--force` to
clear those markers and re-run distillation (regeneration, not replay; dedup
still suppresses duplicate claims). Use
`--no-compile` to extract and register only, and `--create-project` to create a
missing project. The low-level `document add` + `compile` pair remains available
for scripted control.

Local-only interfaces: `python -m wikimind.webapp` serves the FastAPI prototype
on `127.0.0.1:8000`; `cd web && npm install && npm run dev` serves the Next.js
workspace demo on `:3000` (engine mode talks to the FastAPI service). Neither
has auth; see `README.dev.md` and `web/README.md`.

## Documentation ladder

1. **`AGENTS.md`** — start here: orientation, invariants, vocabulary, hard rules.
2. **`README.dev.md`** — setup, DB workflow, tests, worktree protocol.
3. **`DECISIONS.md`** — governing decision log (D1–D15); read before design questions.
4. **`docs/contracts/`** — frozen database, parsed-document, and LLM-client contracts.

Also authoritative: `PROJECT.md` (specification), `V0-NOTES.md` (append-only
rulings), and `docs/lanes/PLAN.md` (lane ownership and merge order).
`DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`, `PRE_REGISTRATION.md`, and
`docs/contracts/` are read-only from lane branches.

## Legacy prototype

An earlier "WikiMind AI" web-app README (Next.js, MongoDB, chat) is preserved
in git history. That prototype is not present in this checkout; when it
disagrees with the engineering docs above, the engineering docs win. The
Next.js code under `web/` is a **new local workspace demo** over the FastAPI
prototype, not that legacy product.
