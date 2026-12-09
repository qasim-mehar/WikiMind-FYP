# Chat proposals — G1 summary and G2 synthesis

Proposals are the gated-crystallisation records of CRM-1 (`chat_proposals`,
migration 005; contract §f.4; D9/D15). A proposal is **inert review state**:
creating one never holds the project writer lock across the review period, and
nothing enters the knowledge graph until a human applies it.

## Lifecycle

| State | Meaning | Set by |
| --- | --- | --- |
| `pending` | Awaiting a decision. | Column default on insert; `create_proposal` emits `conversation.proposal_created` |
| `superseded` | A newer proposal of the same kind replaced it before a decision. | `create_proposal` (same lock transaction as the insert) |
| `applied` | Approved; the node was minted and linked through `applied_node_id`. | `chat.promote.apply_proposal` (G1/G2 transaction) |
| `rejected` | Declined by a human. The conversation watermark does not move. | `store.decide_proposal` |

Only `pending` proposals can be decided. Re-deciding a terminal proposal is
refused. There is no delete: the rows are the audit trail.

```text
 answer_turn (G1 due) ──> propose_summary ──> [pending] ──apply──> [applied] + memory node
 user create (HTTP)  ──> propose_synthesis ──>    │                  + watermark advance
                                                 │
                                                 ├──reject──> [rejected]   (watermark unchanged;
                                                 │                          auto G1 throttled)
                                                 └──new same-kind proposal──> [superseded]
```

## Kinds

- **G1 `summary`** — payload `{"summary": str, "summary_through_seq": int,
  "memory_node_id": null}`. Applying mints a `memory` node
  (`chat-memory-<proposal hex[:12]>`), appends its version-1 render (the
  summary text; memory nodes carry no `node_sources`), advances
  `conversations.summary_through_seq`, and emits `memory.compacted` +
  `conversation.summary_updated` + `conversation.proposal_decided`.
- **G2 `synthesis`** — payload `{"title": str, "claim_ids": [uuid...],
  "document_slugs": [slug...]}`. Applying mints a `synthetic` node
  (`chat-synthesis-<proposal hex[:12]>`) with `ledger_blocks` in payload order,
  `node_sources` from the claims' documents, and the deterministic render
  (`- {claim text} [{ref}] ({document_slug})` lines under the title).

Messages are never deleted by either apply path. Creating a new proposal
supersedes only a still-`pending` same-kind proposal for that conversation; it
never rewrites an applied or rejected one. An applied proposal's node is never
edited in place: a later proposal mints a new node/version.

## Who can create and decide

This is a local, single-user tool with no auth (D14): anyone who can run the
CLI or reach the loopback webapp can create or decide a proposal. The web
surface never accepts a client-supplied `project_id`; the project always comes
from server configuration. All proposal operations are scoped by
`project_id`, so ids from another project behave as not found.

Surfaces:

- HTTP: `POST /conversations/{id}/proposals` (kind), `GET .../proposals`,
  `POST /proposals/{id}/decide` (`applied|rejected`).
- CLI: `wikimind conversations proposals list|show|apply|reject`
  (mounted under `conversations` because the root mount list is frozen).

### HTTP create and the synthesis title

The frozen HTTP request body carries only `kind`, while
`propose_synthesis` requires a non-blank title. The service therefore derives
the title with the §d.2 display-title algorithm (explicit conversation title,
else first user message collapsed to one line, truncated to 80 chars, else a
short-id fallback). No wire field was invented; if a future contract adds
`title`, the derivation is the fallback.

## Revalidation at apply time (the rebase)

Applying is one writer-lock transaction. Under the lock it re-checks:

1. The proposal exists in this project and is still `pending`.
2. Its parent conversation exists, is `active`, and belongs to the project.
3. G1: payload shape; `summary_through_seq >= 1`; not below the current
   watermark (stale proposals refuse); not an identical summary at the same
   watermark; not beyond the last message; the target seq names an assistant
   message of this conversation. A manual watermark advance therefore makes an
   older proposal refuse instead of rewinding.
4. G2: the citation gate is **re-derived from stored assistant-message
   citations** (a forged payload with uncited claims refuses); every claim
   still exists in the project; its citation node is not archived/retracted.
5. The minted node exists in the project before `applied_node_id` is written
   (`chat_proposals.applied_node_id` has no FK; see limitations).

Failures roll back the whole transaction: the proposal stays `pending`, no
node/version/ledger row survives. A retry after a failed transaction is safe;
a retry after a committed apply is refused as non-pending and cannot mint a
second node.

## Cadence and cost

- G1 is triggered automatically by `answer_turn` when the loaded context has
  at least `SUMMARY_TRIGGER_TURNS - 1` (19) assistant turns past the watermark
  (the just-persisted turn makes 20; the context window is clamped at
  `MAX_CONTEXT_TURNS`) and no summary proposal is pending. Generation is one
  metered `qa.summarise` call (plus at most one validation retry), counted
  inside the per-turn D11 envelope.
- After a **rejection**, the watermark is unchanged, so the due check stays
  true. Automatic regeneration is throttled: `propose_summary` refuses until a
  fresh trigger window (`REJECTED_SUMMARY_RETRY_TURNS`, currently 20, new
  assistant turns past the rejected proposal's watermark) accumulates. An
  explicit HTTP create passes `regenerate=True` and is not throttled. This
  prevents a rejected proposal from costing a summarise call on every
  subsequent turn.
- G2 creation is explicit only and makes no LLM call (its body is a
  deterministic render).
- Applying/rejecting makes no model calls.

## D9 lock story

- Generation (the `qa.summarise` call, G2 payload construction) runs
  **lock-free**; a test asserts `writer_lock_held(...) is False` inside the
  drafter call.
- The pending proposal row never holds the lock between requests.
- `create_proposal` takes the lock only for its short supersede+insert
  transaction (and emits its event there).
- `apply_proposal` holds the lock for the entire revalidate → mint →
  update-status → emit-event transaction; `_insert_version1` verifies the lock
  before minting (Ruling 14).
- Rejection takes the store's short decision transaction.

## Known limitations

- `chat_proposals.applied_node_id` has **no FK** to `nodes` (migration 005).
  This lane may not add a migration. The gated apply path validates the node
  in code and is the only shipped surface that writes a node id; the raw
  `store.decide_proposal(..., applied_node_id=...)` API remains unvalidated
  and must not be called by surfaces (it can also mark a proposal applied with
  a NULL node and no watermark advance). The HTTP request model ignores a
  smuggled `applied_node_id`.
- There is no DB uniqueness backstop for "one pending proposal per
  (conversation, kind)"; supersession is application logic inside the writer
  lock. A direct SQL insert could create two pending rows.
- `--reason` on `proposals reject` is echoed only: `chat_proposals` has no
  reason column and no schema change is allowed in this lane.
- The G1 apply trusts the stored summary text; the watermark/seq predicates
  are revalidated, but the text is not re-derived from the messages. Like
  `store.update_summary`, it allows replacing the summary text at the *same*
  watermark, so a newer manual summary at that watermark can be overwritten.
- The 50-claim cap is enforced at both create and apply; the apply check is a
  defensive bound, not a contract clause.

## Rule → test matrix

| Rule | Test |
| --- | --- |
| G1 payload + stale watermark + total rollback | `tests/test_chat_promote.py::test_apply_summary_stale_after_watermark_advanced` |
| G2 citation gate re-derived from stored messages | `tests/test_chat_promote.py::test_apply_synthesis_refused_for_uncited_claim_payload` |
| G2 claim disappeared / citation node retracted | `tests/test_chat_promote.py::test_apply_synthesis_refused_when_claim_disappears`, `::test_apply_synthesis_refused_when_citation_node_retracted` |
| Post-mint failure rolls everything back | `tests/test_chat_promote.py::test_apply_rolls_back_on_post_mint_failure` |
| Apply-time 50-claim bound | `tests/test_chat_promote.py::test_apply_synthesis_refuses_payload_over_the_claim_cap` |
| Malformed UUID arguments raise the store error family | `tests/test_chat_promote.py::test_apply_proposal_rejects_malformed_uuid_arguments` |
| Cross-project proposal is not found | `tests/test_chat_promote.py::test_decide_bad_decision_and_cross_project_apply`, `::test_applied_node_id_is_minted_in_the_proposal_project` |
| `applied_node_id` guard rejects a cross-project node | `tests/test_chat_promote.py::test_require_project_node_rejects_cross_project` |
| Rejection cadence (auto) and explicit bypass | `tests/test_chat_promote.py::test_propose_summary_after_rejection_waits_for_a_fresh_window`, `::test_propose_summary_explicit_regenerate_bypasses_rejection_cooldown` |
| D9: drafter call is lock-free | `tests/test_chat_promote.py::test_propose_summary_payload_metering_and_lock_free` |
| CLI end-to-end: turn → G1 → apply → watermark → context | `tests/test_qa_cli_chat.py::test_proposals_apply_summary_end_to_end` |
| CLI G2 forged payload refused, nothing minted | `tests/test_qa_cli_chat.py::test_proposals_apply_g2_forged_payload_refused` |
| CLI G2 positive apply (node, ledger, version) | `tests/test_qa_cli_chat.py::test_proposals_apply_synthesis_end_to_end` |
| CLI list/show/reject + exit codes | `tests/test_qa_cli_chat.py::test_proposals_list_all_show_and_reject` |
| HTTP apply/reject route with an injected service | `tests/test_webapp_chat.py::test_proposal_apply_and_reject_http_with_fake_service` |
| HTTP create → apply on the real DB; smuggled `applied_node_id` ignored; stale watermark 409 | `tests/test_webapp_chat.py::test_summary_proposal_create_and_apply_http_db_backed` |
