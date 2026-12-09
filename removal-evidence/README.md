# Removal re-derivation evidence

Lane: `p3-removal-rederivation`. Environment: sandbox PostgreSQL 18 + pgvector,
Python 3.11 venv, no API keys, no network needed by the drills.

Files:

- `README.md` (this file)
- `RESULTS.md` -- recorded drill results and the negative control
- `drill-results.json` -- `wikimind integrity drill --json --seed 0` output
  (six hand-authored drills, 38 oracle claims, M6 = 0)
- `drill-negative-control.json` -- all six drills (including the fresh one) with
  re-derivation disabled; M6 = 20, proving the oracle can fail

The manifest is `SHA256SUMS.txt` (CRLF, per the Gate C evidence-manifest rule);
every listed path was asserted git-tracked by the command that generated it.
Regenerate with the commands in `RESULTS.md`.
