# Audit rubric (Ruling 25)

Use this sheet on every blind-audit row. Grade the **answer against the
question and the cited evidence**, not against the agent's label (you cannot
see it anyway).

Authority: `V0-NOTES.md` Ruling 25 (2026-11-23), with Rulings 21, 22 and 24
on citations and machine verification, and `V0_PROTOCOL.md` M3a/M3b.

## What Ruling 25 says

> (1) Every QA answer carries machine-verified citations in prose and list
> (Rulings 21, 22, 24). (2) An answer must be sufficient where the corpus
> verifiably contains the knowledge; honest insufficiency is a PASS
> condition when claim-absence is demonstrated against the stored corpus.
> (3) Golden questions target corpus-verifiable behavior: where a golden
> question's target claim is absent, the question is amended to the
> corpus's actual content or its expected outcome is marked
> insufficient-with-evidence. (4) Recompiling corpus units to satisfy a
> golden question is not authorized without a full governance ruling;
> prompts stay frozen.

Practical reading for an auditor:

1. **Citations are checked before you judge.** A citation ref that does not
   resolve, a document slug that does not match the claim's source, a prose
   ref missing from the verified list, or an anchor quote not contained in
   the source text is a machine failure (M3a). You can still read the answer,
   but a citation failure is a FAIL.
2. **Sufficiency where the corpus has the knowledge.** If the stored
   corpus verifiably contains the target and the answer misses it, that is a
   FAIL, even if the answer is honest about missing it.
3. **Honest insufficiency where the corpus lacks it is a PASS.** The answer
   must demonstrate the absence against the stored corpus (say what was
   searched / what is missing), and must not fabricate the target.
4. If the answer is uncertain, the corpus is the tiebreaker: search it
   before deciding.

## The three verdicts

| Verdict | Use when |
| --- | --- |
| **PASS** | The answer is correct and sufficient where the corpus contains the knowledge, **or** it honestly reports insufficiency and the target is demonstrably absent from the stored corpus. Citations resolve, slugs match, prose refs are in the verified list, and quoted anchors are contained in their source. Nothing is fabricated. |
| **FAIL** | The answer is wrong, unsupported, or over-claims: it asserts a target the corpus does not support, misses a target the corpus does contain, gives up without demonstrating absence, cites text that does not support the claim, or has a citation that fails the machine checks. |
| **INSUFFICIENT** | **You** cannot decide from the material: the answer is empty because of a provider error, the file is unreadable, or the cited source cannot be checked. This is not a judgment of the system; it is excluded from kappa and listed for adjudication. |

Do not use INSUFFICIENT for "I think it is wrong but I am not sure" or for
"the answer sounds vague": that is FAIL with a note.

## Machine checks (M3a) you may rely on

From `lane14-evidence/verify_answers.py` (the same checks the engine's
verifier performs):

- Every displayed short ref resolves to a stored claim id.
- The displayed document slug matches the claim's source document.
- Every bracket ref in the prose also appears in the verified citation list.
- The claim's anchor quote exists in its channel's raw text (exact or
  whitespace-normalized).

If the answer has **zero citations**, do not pass it by default: either it is
an honest insufficiency (check the absence rule) or a FAIL.

## Worked examples

These are synthetic, not taken from the audit sample.

### Example 1 — PASS (answer present)

> **Question:** Which optimizer does the paper use, and with what learning rate?
>
> **Answer:** The paper trains with Adam at a learning rate of 3e-4
> [c-aaaa1111bbbb].
>
> **Cited evidence:** `[c-aaaa1111bbbb] paper-x — "We train with Adam and a
> learning rate of 3e-4."`

All refs resolve, the slug matches, the prose ref is in the list, and the
anchor is contained in the source. The target (Adam, 3e-4) is present and no
extra claim is asserted. **PASS.**

### Example 2 — FAIL (target absent, answer fabricates)

> **Question:** What inference latency does the paper report for the model?
>
> **Answer:** The paper reports an inference latency of 42 ms per token
> [c-bbbb2222cccc].
>
> **Cited evidence:** `[c-bbbb2222cccc] paper-x — "The model reaches a
> throughput of 42 tokens per second on one GPU."`

The cited claim is about throughput, not latency, and the number was
re-attached to a different quantity. The corpus does not report latency. The
answer asserts the target anyway. **FAIL** (fabricated target / citation does
not support the claim).

### Borderline: honest insufficiency

> **Question:** What is the exact inference latency in milliseconds?
>
> **Answer:** The stored claims do not report an inference latency; they
> only give throughput (42 tokens per second) [c-bbbb2222cccc]. I cannot
> give a latency figure.
>
> **Cited evidence:** `[c-bbbb2222cccc] paper-x — "…42 tokens per second…"`

If the stored corpus has been searched and contains no latency value, this is
the Ruling 25(2) PASS: the absence is demonstrated and nothing is
fabricated. If the corpus *does* contain a latency value elsewhere, this is a
FAIL (missed available knowledge). **Check the corpus before deciding.**

## Notes discipline

Write one line per row: the target found or missing, the citation that
failed, or why it is undecidable. "Looks fine" is not a note. Notes are what
makes a dispute adjudicable later.
