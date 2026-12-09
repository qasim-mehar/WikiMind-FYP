# V0 interview script (M7) — field-ready

Source of truth: `V0_PROTOCOL.md` § Interviews and `DECISIONS.md` D13.
This is a field refinement of `docs/v0/interview-script.md`; the original
stays untouched. Interviewer: the human. Five interviews, run in parallel
with the Week 2 build.

- Participant code: `________`
- Date / start time: `________`
- Interviewer: `________`
- Duration target: 30–40 minutes (warm-up 5, core 15–20, probes 10, close 5)
- Recording: only with consent; otherwise take notes and read them back.

---

## 1. Consent note (read aloud before anything else)

> "Thanks for making time. I'm studying how researchers keep literature
> reviews current. I'm going to ask about things you've actually done, not
> about any product. There are no right answers and nothing is being sold.
> With your permission I'll take notes / record this so I don't misquote
> you; you can skip any question or stop at any time, and anything you say
> will be written up without your name. Is that okay?"

Record consent: `yes / no` · recording: `yes / no` · initials: `____`

If the participant asks what this is for before the end, use the redirect:
> "I'm looking at how reviews stay current in practice. I'll explain more
> at the end."

## 2. Ground rules for the interviewer (do not read aloud)

- Ask about **past behaviour only**. Never ask what they think of a product,
  what they would use, or what they would pay.
- **Do not describe the product** until the final disclosure section.
- Do not nod toward a pain: no "that must have been painful?", no listing
  options they did not mention, no finishing their sentences.
- Follow up with "what happened next?", "how long did that take?", "what
  did you change?" — not with "wouldn't it be useful if...".
- Score the pain as confirmed **only if their past behaviour cost them time
  or caused an error**. Politeness, enthusiasm and hypotheticals do not
  count.
- Silence is a tool: after an answer, wait three seconds before probing.

## 3. Warm-up (past projects, no product)

1. "What are you working on right now, and what kind of review is it?"
2. "Tell me about the last review you finished or updated."

## 4. Core questions (verbatim, from the protocol)

Ask both, in this order, before any probes:

1. **"What did you do the last time a cited paper was retracted,
   contradicted, or superseded?"**
2. **"How do you keep a review current?"**

## 5. Clarifier probes (behavioural, product-free)

Use only to pin down concrete evidence for the M7 scoring rule:

- "Roughly when did that happen, and how long did it take you end to end?"
- "What exactly did you have to change — notes, bibliography, conclusions,
  or nothing?"
- "Was anything you had already written wrong until you caught it?"
- "How did you even find out the paper had retracted / been contradicted /
  been superseded?"
- For question 2: "Walk me through the last time you revisited a finished
  review. What did you check, and had anything changed since you wrote it?"
- "Who else was involved, and what did they need from you?"

## 6. Close (still before disclosure)

- "Is there anything about keeping a review current that I should have
  asked and didn't?"
- Thank them, confirm how the notes will be used, stop any recording.

## 7. Scoring sheet (fill in within 10 minutes of the interview)

This sheet may be committed as evidence: use the participant code only. No
names, initials, emails, or affiliations — those stay in the private
identity map outside the repository.

| Field | Entry |
| --- | --- |
| Participant code | |
| Role / field (non-identifying) | |
| Inside or outside your network | inside / outside |
| Incident evidence (what they did, verbatim quotes) | |
| Cost evidence (time lost, or error caused) | |
| Verdict | **PASSED** / **NOT-PASSED** |
| Why the verdict (one line) | |

Scoring rule (M7):

- **PASSED** = past behaviour shows the retraction/contradiction/supersession
  problem cost them time **or** caused an error. Quote the evidence.
- **NOT-PASSED** = no incident, no cost, hypothetical only, or politeness
  only.
- When in doubt, quote the answer and mark NOT-PASSED; the H2 audit can
  revisit it against the transcript.

## 8. Synthesis template (maps answers to M7)

Fill one row per participant, then total:

| # | Participant | Network | Incident? | Time lost or error? | M7 verdict |
| --- | --- | --- | --- | --- | --- |
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |
| 4 | | | | | |
| 5 | | | | | |

- `M7 = PASSED participants / 5`; gate: **at least 3 of 5**.
- Network rule: **at least 3 participants outside your own network**.
- Question rule: core questions asked verbatim, in order, before probes.
- H2 gate needs: 5 transcripts, M7 verdict recorded, network-rule evidence
  intact.

## 9. Final section — disclosure (only after all questions)

Only once sections 4–6 are complete, the product may be described briefly,
for goodwill and for the participant's understanding of what the notes feed
into. Keep it short (2–3 sentences). Anything the participant volunteers
after this point is **off-M7 material**: note it separately, and do not ask
product-feedback questions.

> Optional disclosure wording: "The work I'm doing is called Compendium:
> it's about keeping a researcher's synthesis current when the literature
> changes. That's the whole pitch; I'm not testing it with you today."

## 10. Output

- One transcript/notes file per participant: `docs/v0/interviews/<code>-<date>.md`
  (or the path the project owner specifies); keep raw PII out.
- Filled scoring sheet for each participant, plus the synthesis table, go
  to the H2 gate report.
- H2 gate requires: 5 transcripts, M7 verdict recorded, network-rule
  evidence intact.
