# OKF brief export (G3)

The G3 crystallisation gate exports a conversation's living brief as an
[OKF v0.2](https://github.com/GoogleCloudPlatform/open-knowledge-format)
bundle. `src/wikimind/chat/okf_export.py` is the only OKF-aware module
(PROJECT.md §3); this document records what the bundle contains, how it
maps to the pinned spec, what is deliberately omitted, and the contract
amendment the conformant layout requires.

## The pin

| | |
| --- | --- |
| Spec | OKF **v0.2** (`SPEC.md`) |
| Pin commit | `ad30107c31c06aec8a7d5636e0d1058118604e6f` (`ad30107`) |
| Canonical repo | `GoogleCloudPlatform/open-knowledge-format` |
| License | Apache-2.0 |
| Governance record | `V0-NOTES.md` O2 (checked 2026-10-16, CLOSED) |
| Constants | `OKF_SPEC_VERSION = "0.2"`, `OKF_SPEC_COMMIT = "ad30107"` |

A spec bump needs a new ruling naming `ad30107` as its predecessor; a
catalog listing is not evidence. The bundle declares its target version
with `okf_version` in the root `index.md` (SPEC §12) and nothing bumps it
implicitly.

## What is emitted

`export_brief(store, project_id, conversation_id, *, out_dir, model=None)`
writes one bundle directory and returns `out_dir`:

| Path | OKF role | Content |
| --- | --- | --- |
| `index.md` | Reserved directory listing (§8) | Frontmatter carries only `okf_version: "0.2"`; body links every concept with `/`-rooted bundle links. Written **last** as the completeness marker. |
| `brief.md` | Concept `type: conversation-brief` | The living brief rendered as `## Question / Findings / Contradictions / Gaps / Sources` sections. |
| `<source>.md` | Concept `type: source-signal` | One per brief source, named by a sanitized, collision-suffixed filename derived from the slug; body lists the assistant turns citing that source (`- seq {n} assistant tier={tier or -}` or `- (none)`). |
| `log.md` | Reserved update log (§9) | Date-grouped entries, newest first, from message timestamps. |

Example frontmatter (values are illustrative):

```yaml
# index.md
---
okf_version: "0.2"
---

# Concepts

* [My Research](/brief.md) - Living research brief for the conversation My Research.
* [paper-a](/paper-a.md) - Source signals for the document paper-a.

# brief.md
---
type: "conversation-brief"
title: "My Research"
description: "Living research brief for the conversation My Research."
generated: {"by": "wikimind-chat/none", "at": "2026-01-02T03:04:05Z"}
turn_count: 2
sources: [{"id": "paper-a", "resource": "/paper-a.md", "title": "paper-a"}]
---

# paper-a.md
---
type: "source-signal"
title: "paper-a"
description: "Source signals for the document paper-a."
generated: {"by": "wikimind-chat/none", "at": "2026-01-02T03:04:05Z"}
---
```

Rules the exporter holds:

- **Actor convention (§7):** `generated.by` is `wikimind-chat/<model>` when
  the caller names the composing model, else `wikimind-chat/none` (the
  store keeps no per-turn model, so `none` is the honest default).
- **Timestamps (§5):** every timestamp is an ISO 8601 UTC datetime with an
  explicit offset (`…Z`). `generated.at` is the conversation's
  `updated_at` (its last meaningful change), not the export wall-clock, so
  output is deterministic.
- **Sources (§5.1):** a list of mappings. `id` is the wiki document slug
  (kept unique even if a malformed brief repeats one), `resource` is the
  bundle-relative path of that source's signal concept, `title` is the raw
  slug. No separate `wiki_sources` extension is needed: `sources[].id`
  preserves the wiki slug and the entry order preserves the brief order.
- **Extensions (§4.1):** `turn_count` on the brief is a producer-defined key;
  consumers must tolerate unknown keys.
- **Filenames:** slugs are flattened to `[A-Za-z0-9._-]`; reserved stems
  `index`/`log` become `index-source`/`log-source`; Windows device stems
  (`CON`, `NUL`, `COM1` …) get a `-source` suffix; collisions are detected
  case-insensitively (so `A.md`/`a.md` cannot clobber each other on
  Windows/macOS) and, including against `brief.md`, get deterministic
  `-2`, `-3` … suffixes; the 255-byte UTF-8 limit is checked before
  anything is written.
- **Read-only export:** writes only under `out_dir`, never the database or
  the graph, and does not recompute the brief. Files are replaced
  atomically (a pre-existing symlink is replaced, not followed, and a
  failed write never truncates the previous good file); `index.md` is
  written last; unrelated pre-existing files are left untouched.
- **YAML-safe strings:** every frontmatter value is emitted as a YAML
  double-quoted scalar with JSON escapes, plus `\u`/`\U` escapes for
  characters YAML cannot carry raw (DEL, C1 controls, noncharacters, lone
  surrogates) and for NEL/U+2028/U+2029, which YAML 1.1 consumers fold as
  line breaks. Timestamps are zero-padded to four-digit years.

## Conformance mapping

| OKF v0.2 | Requirement | Evidence in this bundle |
| --- | --- | --- |
| §3, §3.1, §11(3) | `index.md`/`log.md` are reserved, not concepts | They are emitted only as a listing and an update log; source slugs remap away from those stems. |
| §4, §11(1) | Every non-reserved `.md` has parseable frontmatter | Every concept starts with a `---` block. |
| §4.1, §11(2) | `type` present and non-empty | `conversation-brief`, `source-signal`. |
| §5 | Timestamps are ISO 8601 with explicit offset | `generated.at` via `_iso_z`; checked by the conformance test. |
| §5.1 | `sources` entries are mappings with required `resource` | `{id, resource, title}`; each `resource` resolves in the bundle. |
| §5.2 | `generated: {by, at}`; `verified` optional | `generated` emitted; `verified` never emitted in v1. |
| §6.1 | Links are bundle-absolute or relative | Index links are `/`-rooted; the test resolves every link. |
| §7 | Actor convention | `wikimind-chat/<model>` or `wikimind-chat/none`. |
| §8, §12 | Root `index.md` carries only `okf_version` | Single-key frontmatter, string value `"0.2"`. |
| §9 | Log is date-grouped, newest first, `YYYY-MM-DD` | Grouped from message `created_at` in UTC. |
| §11 | Consumers tolerate unknown types/keys, broken links, missing optional families | The test parser is permissive by construction; extensions are confined to frontmatter keys. |

## Deliberately omitted

- **`verified`** — v1 has no source field to copy and no human/process
  verification event exists; emitting it would fabricate trust. It stays
  human/process-only (D15, contract §f.4).
- **Confidence floats / scores** — the bundle records signals (source
  lists, counts, timestamps); a consumer derives tiers. Never a score.
- **`status`, `stale_after`** — the brief snapshot has no lifecycle state;
  absent `status` means `stable` (§5.4).
- **`tags`, `resource`** — no taxonomy, and there is no canonical URI for a
  conversation brief.
- **Per-source credibility signals** (`author`, `usage_count`,
  `last_modified`, `usage_window`) — not tracked for brief sources.
- **Attested Computation family** (§10) — nothing here is a computation.
- **Per-claim footnotes** (§5.1) — the brief export does not attribute
  individual claims; verified citations stay on the answer path.
- **Node-level OKF projection** — PROJECT.md §6.2 describes node
  frontmatter, but no node exporter is implemented yet; this module lays
  the format helpers for that future work.

## Contract amendment (proposed 2026-12-09; requires human sign-off)

`docs/design/crm1-contract.md` §f.4 (frozen, adopted by D15) describes the
old bundle: the brief as `index.md` with `generated_by`/`created_at`, a
slug-list `sources`, and a flat oldest-first `log.md`. That shape violates
OKF §8/§9/§11: reserved files must be a listing and an update log, and
`sources` entries need a `resource`. Per the P7 stop condition this is the
proposed amendment, not an applied one.

**Amends C13/§f.4.** Replace the G3 paragraph (contract lines 1143–1155)
with:

> **G3 (OKF export).** `export_brief(store, project_id, conversation_id,
> *, out_dir, model: str | None = None) -> Path` (the only OKF-aware
> module; OKF v0.2 pinned at commit `ad30107`, V0-NOTES O2). Bundle:
> - `index.md` (reserved, SPEC §8) — frontmatter carries only
>   `okf_version: "0.2"`; body lists every concept with `/`-rooted
>   bundle links.
> - `brief.md` (concept, `type: conversation-brief`) — frontmatter
>   `{type, title: <display title>, description, generated: {by:
>   wikimind-chat/<caller-supplied model, the composing model when known,
>   or "none">, at: <conversation updated_at ISO-Z>}, turn_count: <int>,
>   sources: [{id: <slug>, resource: /<bundle file>, title: <slug>}]}` +
>   body = brief rendered as sections.
> - one concept file per source (concept, `type: source-signal`), named by
>   the sanitized, collision-suffixed filename derived from the slug —
>   frontmatter `{type, title: <slug>, description, generated: <same>}` +
>   body listing citing turns.
> - `log.md` (reserved, SPEC §9) — date-grouped (`## YYYY-MM-DD`) entries,
>   newest first, one bullet per message `* seq {n} {role} tier={tier or -}`
>   from message timestamps.
>
> **Signals only** (source lists, counts, timestamps); no confidence float
> anywhere; **v1 never emits `verified`** (no source field exists in the
> implemented schema — when one lands, copying requires a contract
> amendment). Export writes only under `out_dir`; no DB writes, no graph
> writes. Source filenames stay path-traversal-safe, reserved stems are
> remapped, collisions get deterministic suffixes, the 255-byte filename
> limit is checked before writing, and `index.md` is written last.

C13's pinning test stays `tests/test_chat_okf_export.py`.

## v0.3 migration delta (future note)

No version bump is authorized. When OKF publishes a new version:

1. Record a new ruling in `V0-NOTES.md` naming `ad30107` as the
   predecessor and the new pin commit.
2. Update `OKF_SPEC_VERSION` / `OKF_SPEC_COMMIT` in `okf_export.py` and
   re-run the conformance test against the new spec text.
3. Read the new spec's "Changes from v0.2" section for breaking changes
   (v0.2 itself renamed `timestamp` → `generated.at` and moved the body
   `# Citations` list into `sources`), and adjust only what the ruling
   covers.
4. v0.2 consumers remain permissive (§11), so the bundle's single
   `okf_version` declaration is the only switch.

## Tests

`tests/test_chat_okf_export.py` (DB-free `FakeStore`) covers: the pin
constants; bundle structure and signal content; the actor when a model is
supplied (whitespace and provider prefixes flattened to one token);
reserved/unsafe slugs and `brief.md` collisions; missing and archived
conversations; the display-title algorithm; filename collisions; the
255-byte refusal before any write and the accepted 255-byte boundary;
date-grouped newest-first logs (including out-of-order timestamps and
non-UTC offsets); empty briefs; weird slugs (empty, unicode, brackets,
200 chars, duplicates) with a 120+ source list; YAML-illegal characters;
ancient years; case-insensitive and Windows device-name collisions;
short-page paging and a store that never advances; symlink replacement;
refusing a directory target or a non-directory `out_dir`; containment of
traversal slugs; unrelated files surviving a failed export with no stale
`index.md`; float rejection; and a lone surrogate failing as
`ChatStoreError`. A conformance helper parses every emitted file as an
outside consumer would (strict JSON-subset frontmatter, no plain-scalar
fallback) and checks the reserved-file rules, required frontmatter,
timestamp/actor formats, `sources` shape and link resolution, and the
absence of `verified` keys and confidence floats.

## Limitations

- Re-exporting into the same directory never removes stale `<source>.md`
  files from a previous brief, and unrelated pre-existing files stay
  untouched; `index.md` is the authority for what the current export
  contains, so a reused directory is not necessarily a conformant bundle
  as a whole.
- The conformance test uses a minimal YAML-subset parser, not a full YAML
  implementation; the exporter emits JSON flow values, which are a subset
  of YAML 1.2. (Emitted frontmatter has also been cross-checked once with
  PyYAML during review; PyYAML is not a repo dependency and that check is
  not part of the suite.)
- `sources[].resource` points at the in-bundle signal concept, not at the
  wiki document itself (project documents have no URL base in the bundle).
- Naive datetimes (no `tzinfo`) are interpreted as UTC.
- A lone surrogate in body content cannot be UTF-8 encoded: the export
  fails with `ChatStoreError` and leaves the previous file intact
  (frontmatter values are escaped and survive; body text is not escaped).
- No in-repo consumer calls `export_brief` yet; the bundle is the
  interchange artifact, so external OKF tools are the real consumers.
