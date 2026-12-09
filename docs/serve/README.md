# `serve/` — the read API and node-card projection

`src/wikimind/serve/` is the read surface `PROJECT.md` §8/§10.2 describes as
**progressive disclosure**: a caller reads a cheap projection first, then loads
full bodies only for the nodes it selected. It is a small, read-only,
project-scoped library plus the `wikimind read ...` CLI. There is no web UI,
no auth, and no ranking policy here.

```
list_nodes / project_overview / node_card   ← cheap projection
        │  pick a slug
        ▼
node_page / claim_detail / export_node_okf   ← full bodies and passages
```

## Library surface

All functions take an open `psycopg.Connection` (dict or tuple rows are both
accepted) and a `project_id: UUID`. Every function validates that the project
row exists (`NotFoundError`) and filters every query by `project_id`.

| Function | Returns |
| --- | --- |
| `resolve_project(conn, ref)` | `ProjectRef(id, name)`; delegates to `wikimind.compile.graph.resolve_project` (canonical, dict-row contract) |
| `project_overview(conn, project_id)` | node counts by type/status, document/claim/edge counts, last activity |
| `node_card(conn, project_id, slug, *, top_claims=5)` | the progressive-disclosure unit (below) |
| `node_page(conn, project_id, slug, *, include_claims=True, include_edges=True, limit=20, offset=0)` | rendered current version + paginated claims + paginated typed edges with provenance |
| `claim_detail(conn, project_id, claim_id)` | claim text, anchor quote/span, document, channel, citation-node status, trust |
| `list_nodes(conn, project_id, *, node_type=None, status=None, limit=20, offset=0)` | cheap node summaries |
| `export_node_okf(conn, project_id, slug)` | one OKF v0.2 concept file string |

Models are frozen dataclasses in `serve/models.py`; errors are in
`serve/errors.py` (`NotFoundError`, `InvalidRequestError`).

## Node card fields

| Field | Definition |
| --- | --- |
| `slug`, `node_type`, `status` | verbatim from `nodes` |
| `title` | **derived from the slug**: last segment, `-`/`_` split, words capitalized (`entity/transformer-architecture` → `Transformer Architecture`), ≤80 chars |
| `description` | **derived from the first claim** in canonical order, whitespace-collapsed and clipped to ≤160 chars (word boundary + `…`); the title stands in when there are no claims |
| `claim_count` | claims attached to the node: ledger blocks of the node plus claims citing it |
| `top_claims` | first `k` attached claims as `{claim_id, ref, text}`; `text` is clipped to 200 chars |
| `source_documents` | supporting documents as `{slug, sha256_prefix}` (12 hex chars of the digest) |
| `trust` | derived tier, see below |
| `current_version` | `node_versions.version` of the current version, or null |
| `updated_at` | the node's `created_at` — `node_versions` rows carry **no timestamp**, so no finer-grained update time exists to report |

The `nodes` table has no `title`/`description` columns even though
`PROJECT.md` invariant 2 requires them. The card derives them deterministically
instead of changing the frozen schema; a future schema option is adding
`nodes.title`/`nodes.description` (or a per-version metadata column), at which
point these derivations become fallbacks.

### `top_claims` ordering

There is **no claim-level retrieval score** in the schema: claims are not
embedded, and the QA path computes a score internally then discards it. The
card and page therefore order claims deterministically by
`(ledger position, claim id)`, ledger-less claims last. If claim-level
relevance is ever needed, the honest fix is a persisted claim embedding plus
a retrieval function, not a heuristic here.

### `trust` (minimal documented subset)

`PROJECT.md` §12 defines trust as source credibility + verified + corroboration
count. The implemented schema stores none of the first two (no `verified`
column, no credibility field), and lane P10 has not merged, so `serve` computes
the documented subset below (`trust_tier()` in `serve/api.py`):

| Condition | Tier |
| --- | --- |
| `status` is `archived` or `retracted` | `low` |
| at least one incident `contradicts` edge | `low` |
| at least two distinct source documents | `medium` |
| otherwise | `low` |

`high` is reserved and **currently unreachable** because it requires the
verification signal the schema does not store. When P10 adds verified/
credibility data, it should replace `trust_tier`, not fork it.

## Pagination

`node_page` and `list_nodes` take `limit` (1–1000) and `offset`. Pages are
stable and deterministic under ties because every ordering has a total
tie-breaker:

| Result set | Order |
| --- | --- |
| nodes | `(slug, id)` — slug is unique per project |
| node claims | `(ledger position NULLS LAST, claim id)` |
| node edges | `(edge_type, direction, other slug, edge id)` |

A `Page[T]` carries `items`, `total`, `limit`, `offset`, and `has_more`.
`node_page.claims`/`edges` are `None` when the caller did not request them,
which is distinct from an empty page.

## OKF node export

`export_node_okf` returns one OKF v0.2 concept file: frontmatter, a blank
line, then the body. It follows the conventions of
`src/wikimind/chat/okf_export.py` without editing it; the spec pin comes from
that module's public `OKF_SPEC_VERSION` (`0.2`, pinned at commit `ad30107`).

```yaml
---
type: entity
title: "Transformer Architecture"
description: "The Transformer uses self-attention."
status: active
generated: {"by": "wikimind-serve/none", "at": "2026-12-09T10:00:00Z"}
sources: [{"id": "attention", "resource": "/papers/attention.pdf", "title": "attention"}]
---
# Transformer Architecture

<rendered current version>

## Claims
- [c-…] <claim text> (source: <document slug>)

## Edges
- part_of out concept/attention (sources: attention)
```

Every scalar is JSON text (valid YAML double-quoted syntax); keys are
`lower_snake_case`; `generated.at` is the stored node timestamp, never
wall-clock, so the export is byte-deterministic. `sources[].resource` is the
document's `source_uri`. **No `verified` key and no confidence float is ever
emitted** — the schema stores no verification state (`_yaml_scalar` raises on
any float, mirroring the chat exporter).

## CLI

```text
wikimind read --project <name-or-uuid> [--dsn DSN] overview [--json]
wikimind read ... card <slug> [--top-claims N] [--json]
wikimind read ... page <slug> [--claims/--no-claims] [--edges/--no-edges] [--limit N] [--offset N] [--json]
wikimind read ... claim <claim-uuid> [--json]
wikimind read ... list [--type T] [--status S] [--limit N] [--offset N] [--json]
wikimind read ... export-okf <slug> --out PATH [--json]
```

`--project` is required on the group; `--dsn` defaults to `WIKIMIND_DB`.
`--json` emits the typed read model in declaration order (UUIDs and timestamps
as strings). Exit codes: **0** success, **1** not found (project/node/claim) or
a database read failure, **2** usage (bad options, unknown filter values,
ambiguous project, unreachable database).

## Read-only guarantee

Nothing in `serve/` issues `INSERT`/`UPDATE`/`DELETE`/DDL. Two tests enforce it:
a recording connection wrapper rejects any statement that does not start with
`SELECT`/`WITH`, and the whole surface runs on a connection opened with
`default_transaction_read_only=on`, where any write raises
`ReadOnlySqlTransaction`. Reads never take the project writer lock.

## Deliberately not here

- No writes, no proposals, no migrations.
- No web UI, HTTP server, or auth (Stage 1 scope, D14).
- No LLM calls, embeddings, or ranking policy.
- No semantic search over nodes (that is `index/` + `qa/`); `serve` reads what
  is already compiled.
