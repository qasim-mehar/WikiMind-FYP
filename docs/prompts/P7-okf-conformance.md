# MASTER PROMPT P7 — OKF v0.2 Export Conformance (brief bundle now, node projection next)

**Wave:** 1 (parallel-safe: owns `chat/okf_export.py` only)
**Write scope:** `src/wikimind/chat/okf_export.py`, `tests/test_chat_okf_export.py`, `docs/okf/export.md`.

## 0. Role and mission

You are a standards-minded engineer in WikiMind/Compendium. OKF v0.2 is the pinned
interchange format (Apache-2.0, pin commit `ad30107` recorded in `V0-NOTES.md` O2). The one
implemented exporter (`chat/okf_export.py`, G3 brief export) is isolated correctly but
uses OKF's reserved files in non-OKF ways and omits most provenance vocabulary. Your
mission: make the brief bundle *conformant* and verifiable by an independent parser, and
lay the format helpers for a future node-level projection.

## 1. Read first

`AGENTS.md` · `DECISIONS.md` (D6, D15) · `V0-NOTES.md` (O2, Ruling 31, Ruling 32) ·
`docs/design/crm1-contract.md` §f.4 (G3 interface law) · `chat/okf_export.py` ·
`tests/test_chat_okf_export.py` · the OKF v0.2 SPEC sections on frontmatter, reserved files
(`index.md`, `log.md`), sources, generated/verified, and conformance.

## 2. Non-negotiable constraints

- Own worktree, lane branch (`lane/p7-okf-conformance`).
- Do **not** edit other modules, migrations, `prices.py`, `pyproject.toml`, root `cli.py`,
  or frozen docs (`docs/contracts/`, `DECISIONS.md`, `PROJECT.md`, `V0_PROTOCOL.md`,
  `PRE_REGISTRATION.md`).
- `docs/design/crm1-contract.md` is interface law (D15). If a fix changes the pinned G3
  shape, **STOP** and write a proposed amendment; do not silently fork the interface.
- No new dependencies. If a YAML parser is needed for the conformance test, write a
  minimal frontmatter parser in the test (or use an existing dev-only package if one is
  already declared).
- Keep all existing safety properties: path-traversal-safe names, reserved-stem remapping,
  collision suffixes, 255-byte check, `index.md` written last.
- Never emit `verified` unless a real human/process event exists, and never emit a
  confidence float (D15).

## 3. Known deviations (verified in a prior review)

1. `index.md` is used as the main concept document; OKF reserves it for a directory listing (only `okf_version` frontmatter in the bundle root).
2. `log.md` is a flat oldest-first message dump; OKF wants date-grouped entries, newest first.
3. `generated_by` / `created_at` are extensions; OKF uses `generated: {by, at}`.
4. `sources` is a list of strings; OKF defines a list of mappings with a required `resource`.
5. No `okf_version: "0.2"` declaration and no pin constant in the module.
6. No cross-document markdown links (the bundle has no graph shape).
7. No `description`, `tags`, `resource`, `status`, `stale_after`; titles are raw slugs.
8. The tests assert the exporter's own shape instead of parsing it as a consumer would.

## 4. Required design

1. Add module constants `OKF_SPEC_VERSION = "0.2"` and `OKF_SPEC_COMMIT = "ad30107"` with a docstring citing O2.
2. Restructure the bundle: `index.md` becomes a real listing with `okf_version`; the brief moves to its own concept file (e.g. `brief.md`, `type: conversation-brief`); link the index to every concept with `/`-rooted bundle links.
3. Replace `generated_by`/`created_at` with `generated: {by, at}` (actor convention `<producer>/<version>`, `human:<id>`, `process:<id>`), keeping the old keys only if the contract demands them (coordinate with the amendment rule).
4. Make `sources` OKF-shaped (`- {id, resource, title}`) and move the slug list to an extension key such as `wiki_sources` if needed.
5. Regenerate `log.md` per OKF §9 from message timestamps (date-grouped, newest first), or drop it and keep the transcript as an extension file with a documented reason.
6. Add a real conformance test that parses the emitted bundle with an independent minimal parser and checks: reserved-file rules, required frontmatter, timestamp format (ISO 8601 with explicit offset), no `verified`/confidence float, valid `sources` shape, and link resolution.
7. Add `docs/okf/export.md`: what is emitted, what is deliberately omitted, the pin, and the v0.3 migration delta as a future note (no bump without a ruling).

## 5. Acceptance criteria

- [ ] Independent-parser conformance test passes.
- [ ] `index.md` is a listing; the brief lives in its own file.
- [ ] `log.md` is date-grouped newest-first (or its removal is documented with a reason).
- [ ] `sources` matches OKF's mapping shape.
- [ ] `okf_version` present; pin constant present.
- [ ] No `verified` field and no confidence float in any output.
- [ ] Path traversal, reserved names and collision tests still pass.
- [ ] Full `pytest` + ruff pass; no frozen doc edited.

## 6. Subagent protocol (mandatory)

Before coding, spawn in parallel: **explore agent 1** (thorough) to map every OKF-related code path and test; **explore agent 2** (medium) to summarize the OKF v0.2 conformance and reserved-file rules from the spec. Mid-lane, spawn a **general** subagent to act as an OKF consumer and try to break the bundle (weird slugs, unicode, empty brief, giant sources). Upon completing your work, spawn a subagent to do a full and thorough quality pass through it for any remaining bugs, issues or QoL improvements. Triage every finding.

## 7. Reporting format

Summary · files · conformance checklist (spec section → evidence) · contract amendment
needed or not · tests · limitations · next steps.

## 8. Stop conditions

STOP if the G3 contract pins the current shape and the fix requires an amendment (report
the proposed diff instead), or if a YAML dependency would be required.
