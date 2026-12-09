# MASTER PROMPT P6 — Config, Secrets & Database Safety Hardening

**Wave:** 1 (parallel-safe with P1-P5; the cost-mirror guard lives in root `cli.py`, which P1 owns this wave — report that patch instead of editing it)
**Write scope:** `src/wikimind/config.py`, `src/wikimind/llm/secrets.py`, `src/wikimind/llm/guard.py`, `src/wikimind/db/reset.py`, their tests, docs.

## 0. Role and mission

You are a security-minded senior engineer in WikiMind/Compendium. Two `.env` loaders with
different semantics and two redaction implementations coexist; the guard reloads `.env`
as a side effect of constructing a model client (which makes two "missing key" tests fail
in a checkout that has `.env`); keyword/value DSNs are not redacted; and `db reset
--confirm` can drop the protected corpus database. Fix all of it with tests.

## 1. Read first

`AGENTS.md` (security rules), `docs/contracts/llm-client.md` (config/redaction
sections), `src/wikimind/config.py`, `src/wikimind/llm/{secrets,guard}.py`,
`src/wikimind/db/reset.py`, `src/wikimind/cli.py` (guard, read-only),
`tests/test_db_config.py`, `tests/test_llm_secrets.py`, `tests/test_db_cli.py`.

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p6-config-safety`).
- Do **not** edit root `cli.py` this wave (P1 owns the mount line): produce the exact patch
  in your report. Do not edit other packages, migrations, or frozen docs.
- Never print or log a DSN or key. Redaction is defence-in-depth.
- Keep public helper names importable (`config.redact`, `llm.secrets.redact_secret`) even
  if one implementation moves.
- No new dependencies. No behaviour change that weakens existing guards.

## 3. Known traps (verified in a prior review)

1. `llm/guard.py` calls `load_dotenv()` from `config.py` during client construction,
   mutating `os.environ` after tests delete keys → `test_missing_key_raises` fails for
   Gemini and the judge whenever `.env` exists.
2. `config.py`'s loader ignores `WIKIMIND_ENV_FILE`, `export`, quotes and ` # comment`
   tails, while `llm/secrets.py` honours them. A value like
   `WIKIMIND_MAX_OUTPUT_TOKENS=8192 # cap` crashes client construction via the config loader.
3. `config._DSN_PASSWORD` only matches URI-style DSNs; `host=... password=secret ...` is
   printed unredacted by `Settings.__repr__`/`redact()`.
4. `db/reset.py` protects only `postgres` and `wikimind_template`; `wikimind_live_l3`
   (protected from the webapp and cost mirror elsewhere) can be dropped with
   `db reset --confirm --dsn <corpus>`.
5. The cost-mirror guard in root `cli.py` inspects only `get_settings().db_dsn`, so
   `wikimind add --dsn <corpus>` bypasses it.

## 4. Required design

1. **One `.env` loader.** Make `llm/secrets.py` the single implementation (env-file
   override, `export`, quotes, comment tails) and have `config.py` delegate to it (or
   move it to a neutral module and re-export both names). Remove the implicit
   `load_dotenv()` from client construction, or make it explicit and idempotent with a
   documented precedence. The two failing tests must pass from the repo root with `.env`
   present, without weakening them (do not monkeypatch the loader in the test).
2. **One redaction.** Unify `config.redact` and `llm.secrets.redact*` on a single
   implementation. Extract DSN passwords with `conninfo_to_dict` so both URI and
   keyword/value DSNs are covered. Add tests for both forms and for `Settings.__repr__`.
3. **Corpus protection.** Define a shared `PROTECTED_CORPUS_DATABASES` (at least
   `wikimind_live_l3`) and make `db reset` refuse by parsed database name (not substring)
   with a clear error and exit code. Test it (no destructive action).
4. **Cost-mirror guard.** Improve the helper(s) in `config.py` so the guard can accept the
   effective `--dsn`; write the failing test as `xfail(strict=True)` only if root
   `cli.py` truly cannot be touched this wave, and include the exact one-line patch in
   your report. (Preferred: leave a `cost_mirror_guard_message(dsn=...)`-ready API and
   document the follow-up.)
5. **Docs delta.** List (do not edit) the README.dev.md lines that describe `.env`
   precedence, since the docs lane owns them.

## 5. Acceptance criteria

- [ ] Both previously failing tests pass from the repo root with `.env` present.
- [ ] One loader implementation (grep proves no second parser).
- [ ] Keyword/value DSN redaction test; URI test unchanged.
- [ ] `db reset --confirm` refuses `wikimind_live_l3` by parsed name (test).
- [ ] Cost-mirror guard issue either fixed or precisely documented with an xfail + patch.
- [ ] Full `pytest` + ruff pass; no frozen doc edited.

## 6. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (thorough) to map every `.env`/env
read and redaction call site; **explore agent 2** (thorough) to map reset/protection
behaviour across `db/`, `webapp/config.py`, and `config.py`. Mid-lane, spawn a **general**
subagent to try to leak a secret through reprs, errors, logs and CLI output. Upon
completing your work, spawn a subagent to do a full and thorough quality pass through it
for any remaining bugs, issues or QoL improvements. Triage every finding.

## 7. Reporting format

Summary · files · before/after test evidence · the exact root-`cli.py` patch · docs deltas
· limitations · next steps.

## 8. Stop conditions

STOP if unifying the loaders would change documented precedence in a way that requires a
contract change, or if a test must be weakened to pass.
