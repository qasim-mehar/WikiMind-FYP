# Removal re-derivation evidence

Lane: `p3-removal-rederivation`. Environment: the repo's sandbox PostgreSQL 18 +
pgvector cluster under `/tmp/opencode` (ephemeral), Python 3.11 venv, no API keys
and no network needed.

**Status note.** The sandbox Postgres cluster was wiped by an environment
restart in the middle of the session. The DB-backed runs below were completed
before that restart; they cannot be regenerated in this session. Regenerate with
the commands in `RESULTS.md` once a migrated database is available again.

Files:

- `README.md` (this file)
- `RESULTS.md` -- the recorded run output and the final state

The manifest is `SHA256SUMS.txt` (CRLF, per the Gate C evidence-manifest rule);
every listed path is asserted to be git-tracked by the command that generated it.
