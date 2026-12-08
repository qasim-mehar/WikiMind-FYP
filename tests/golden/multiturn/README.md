# Multi-turn golden fixtures (CRM-1 P4)

Scripted conversations that gate the CRM-1 conversational engine
(`wikimind.qa.chat.answer_turn`, contract `docs/design/crm1-contract.md`
§b.4/§c/§f). The harness is `tests/test_chat_multiturn_eval.py`; this file
documents the fixture format and the interpretive decisions the harness
pins. Fixture texts are synthetic distilled-claim sentences over legal
source identifiers (arXiv papers already used by `tests/golden/
qa_questions.json`); no live corpus is read.

## Coverage (33 fixtures, ≥3 per class)

| Class | Fixtures | Pins |
| --- | --- | --- |
| `anaphora` | mt-anaphora-01..05 | pronoun/demonstrative resolution; chained anaphora; follow-up start-tokens (`also`/`but what`/`how about`/`then`) |
| `ellipsis` | mt-ellipsis-01..03 | leading-and fragments; ≤4-word fragment proxy row of §c.5 |
| `compare-previous` | mt-compare-01..04 | `compar(e|ing|ison)` + plural/demonstrative referent; mt-compare-04 isolates the compare row from earlier rules |
| `topic-shift-isolation` | mt-topic-shift-01..03 | standalone shifts not rewritten; conversation B never sees A terms; empty-history pronoun stays unresolved |
| `meta-summarise` | mt-meta-01..04 | conversation-only answers, tier `meta`, zero retrieval embeds; mt-meta-04 isolates the `^what have we covered` row |
| `generic-tier-c` | mt-generic-c-01..04 | honest tier C, zero citations, zero shaped refs; mt-generic-c-04 pins the empty-general `INSUFFICIENT_ANSWER` row |
| `mixed-tier-b` | mt-mixed-b-01..04 | grounded + general; B and A both hold with `sufficient=False` |
| `archived-carry-over-drop` | mt-archived-01..03 | archived (`tombstone`) claims dropped from carry-over and retrieval |
| `ambiguous-clarify` | mt-clarify-01..03 | unresolvable follow-ups → tier `clarify`, no retrieval billed |

Deferred coverage (recorded, not hidden): summary-only history (the §b.4
synthetic-marker gate) and conversations long enough to trigger G1
(`qa.summarise`) are not yet fixtured; the short fixtures here never pass
the 20-turn G1 trigger. `mt-archived-02` pins retrieval exclusion rather
than prior-citation carry-over (its archived key was never cited first);
carry-over proper rests on mt-archived-01/03.

## Schema (one JSON object per file, filename = `id`)

| Field | Meaning |
| --- | --- |
| `id`, `class`, `title`, `notes` | identity; `notes` records the false-confidence risk the fixture guards |
| `seed_claims[]` | `{key, document, text, node_status}` — seeded claim rows; `key` is the symbolic citation ref the harness maps to a real `c-<12hex>` ref at seed time |
| `turns[]` | `{text, expected_turn_kind, expected_rewritten, expected_tier, expected_sufficient}` plus optional `allowed_citation_refs`, `forbidden_citation_refs`, `conversation` (default `"main"`), `expected_ambiguous`, `max_cost_units`, `max_embed_calls`, `expected_answer_substrings`, `expected_empty_general` (tier C only: answer must equal the frozen `INSUFFICIENT_ANSWER`) |
| `allowed_citation_refs` / `forbidden_citation_refs` | fixture-level **unions** of the per-turn lists (validator asserts equality); per-turn values default to `[]` |
| `forbidden_terms` | substrings that must never reach a later conversation's standalone question (isolation classes) |
| `mutations[]` | `{before_turn, archive_keys}` — harness archives those citation nodes before that turn (tombstone between turns) |
| `max_cost_units` | max metered ledger events per turn (§f: standalone ≤4, meta ≤2, followup ≤6 incl. validation retries and hub batch) |
| `max_embed_calls` | max embedder invocations per turn; meta/clarify turns must be `0` |
| `xfail_reason` | `null`, or a strict-xfail reason encoding a known engine bug (issue note) |

`expected_rewritten` is the standalone question the turn must retrieve on:
raw text for standalone/meta/clarify turns (§a/§c.3 clamp), the resolved
self-contained question for follow-ups. Resolution scoring is exact
equality after whitespace normalisation — a rewrite that merely retrieves
the right claims by luck still fails resolution.

## Oracle and known §c.5 proxy limitations

`classify_turn` expectations are validated against an independent
reimplementation of the frozen §c.5 table in the harness. Two proxy quirks
are pinned deliberately, not hidden:

- A ≤4-word turn with no capitalised word after position 0 classifies as
  an ellipsis follow-up when history is non-empty — including a short
  standalone-looking question such as "What is RAG?" after a prior turn,
  and even "How do both differ?" (4 words). Fixtures therefore word
  mid-conversation standalones longer or with a capitalised entity (see
  mt-compare-02).
- Comparison needs the literal `compar*` stem plus a plural/demonstrative
  referent; "How do both methods differ?" (5 words, no `compar*` stem)
  classifies standalone under the frozen proxy. Fixtures use the
  contract's own phrasings so the eval pins the contract, not an imagined
  smarter router.
- Two contract wordings are pinned by interpretation in the harness
  oracle and should be confirmed with P2: the meta keyword row requires
  BOTH a meta keyword and a conversation referent somewhere in the text,
  and any `"` in the text bars the ellipsis proxy (quoted-title guard).

## Scripted-fake honesty

The integration runner's fake drafter returns `expected_rewritten`
verbatim for `qa.rewrite` calls and builds compose payloads only from
claims actually present in the prompt, so the harness proves routing,
prompt-level retrieval/carry-over hygiene (allowed claims present;
forbidden, archived and distractor claims absent from the claims block;
isolation terms absent from the conversation block; prior turns present),
tier derivation, citation verification and per-turn call accounting
recomputed from the meter — not live-LLM rewrite quality. Live scoring
stays behind an explicit flag and is out of scope for the keyless CI
path. Fake-mode shadow dollars are $0 by construction (fake/local price
rows), so the fake-mode cost gate is ledger events per turn; the §f
$0.02/query gate applies only to live runs.

## Manifest

`SHA256SUMS.txt` (CRLF, two-space separator, basenames) covers the JSON
fixtures and this README. Per Ruling 31 the generator asserts every
listed path is git-tracked before writing. Regenerate after staging:

```sh
git add tests/golden/multiturn tests/test_chat_multiturn_eval.py
python tests/golden/multiturn/make_manifest.py
git add tests/golden/multiturn/SHA256SUMS.txt
```
