# Answer-time claim support (P2)

`verify_citations` proves citation **identity** (Ruling 21): a displayed ref maps
to a claim that was supplied to the model, and the document slug agrees. It does
not prove citation **support**: that the claim entails the sentence carrying it.
This lane adds that second check at answer time, in both answer paths.

## Design

New module: `src/wikimind/qa/entail.py`.

```
SupportStatus   supported | unsupported | unverifiable
SupportPolicy   off | anchor | judge
SupportTarget   ref, canonical claim_id, claim text (one verified citation)
SupportVerdict  ref, claim_id, status, layer ("anchor"|"judge"), reason
SupportReport   verdicts + judge_calls; supported_claim_ids / stripped_refs / counts()
SupportChecker  DB-backed: loads evidence, delegates to check_support()
```

### Layer 1 — anchor (deterministic, free)

For each verified citation:

1. Load `claims.anchor_quote` and `channels.raw_text` (project-scoped).
2. Containment after the parse layer's own `normalize_text` (NFC + whitespace
   collapse): a missing quote is **UNSUPPORTED**, missing evidence is
   **UNVERIFIABLE**.
3. Lexical guard: content-token overlap between the sentence (citation refs
   removed) and the claim. Below `LEXICAL_OVERLAP_THRESHOLD = 0.25` the pair is
   downgraded to **UNVERIFIABLE**. A sentence with no checkable content after
   ref removal is **UNVERIFIABLE**.
4. Otherwise **SUPPORTED** (anchor validity plus lexical connectivity).

The guard can only downgrade, never upgrade. This is M3a re-checked at answer
time plus a cheap relevance guard.

### Layer 2 — judge (metered, opt-in)

When the anchor layer returns SUPPORTED and the policy is `judge`, one call to
the pinned non-Gemini judge (Rulings 10/13) with the new pinned prompt
`qa-entail-v1`:

- returns strict JSON `{"supported": bool, "reason": str}` (`EntailPayload`);
- call site `qa.entail` (the `qa.` prefix is already in the frozen taxonomy;
  `cost.py` and the contract are untouched);
- shadow-priced at the paid twin (Ruling 11), metered by `JudgeClient`;
- inputs are XML-escaped and wrapped as untrusted data (D4/D8);
- any rate limit, transport error, malformed output, or exhausted
  `--support-max-claims` budget is **UNVERIFIABLE**, never SUPPORTED.

`DEFAULT_SUPPORT_MAX_CLAIMS = 8`.

## Integration

- **qa-v0** (`answer_question`): support runs after verification (and after the
  optional reasoning pass, so it always checks the final answer). Anything not
  SUPPORTED is stripped from prose and citation list, and `sufficient` is
  forced to `False` when no supported citation survives. `AnswerResult` gains
  `support`, `verified_citations`, `supported_citations`, `support_stripped`,
  `support_unverifiable`.
- **qa-v1** (`answer_turn` / `_assemble_chat_answer`): the tier table consumes
  only supported citations. Tier A/B require at least one supported verified
  citation; a grounded section with zero supported citations falls to tier C.
  A tier-A answer with an empty grounded section is labeled "Insufficient
  evidence", never "Grounded". `ChatTurnResult` gains the same counters plus
  the report.
- **CLI**: `--verify-support off|anchor|judge` and `--support-max-claims` on
  `ask` and `chat`. The CLI default is `anchor`.

## Defaults (deliberate)

The **library** default is `off` for `answer_question` / `answer_turn`, so
existing importers (webapp, eval) keep today's behavior; the **CLI** default is
`anchor`, the product default. `judge` stays opt-in until calibration
justifies it.

## Calibration

Evidence lives in `qa-entail-evidence/` (`calibration.md`, `calibration.json`,
manifest). Summary on 48 agent-labeled pairs:

| predictor | precision | recall | rejected pairs shown as supported |
| --- | ---: | ---: | ---: |
| anchor | 0.590 | 1.000 | 0.640 |
| judge (32 judged pairs) | 1.000 | 0.615 | 0.000 |

Two independent labelers agreed at kappa 0.960 (one adjudicated disagreement).
The anchor layer is permissive; the judge is conservative and never upgraded a
rejected pair, but its recall is not yet good enough to become the default.
16/48 judge calls were lost to the free-tier daily cap.

## Known limitations

- Calibration used stored Lane 14 answers only; the corpus DB was unavailable,
  so anchor containment was replayed from the stored M3a result.
- Labels are agent labels needing human spot-check, not human labels.
- Judge coverage was capped by the provider; the judge replay projection
  assumes independence.
- The judge adds one metered call per supported citation (up to the cap), which
  is real per-query cost; it stays opt-in partly for that reason.

## Reproduce

```sh
python qa-entail-evidence/build_sample.py
# labels: qa-entail-evidence/label_rubric.md -> labels_a.json / labels_b.json
python qa-entail-evidence/adjudicate.py
python qa-entail-evidence/run_judge.py        # metered; needs OPENROUTER_API_KEY
python qa-entail-evidence/calibrate.py
python qa-entail-evidence/manifest.py         # Ruling 31: asserts every path is git-tracked
```
