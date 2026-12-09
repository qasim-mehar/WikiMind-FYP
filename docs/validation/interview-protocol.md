# Interview protocol (M7)

Companion to `docs/validation/interview-script.md`. The protocol in
`V0_PROTOCOL.md` is the authority; this page is the practical procedure for
recruiting, recording, and synthesizing the five interviews without
contaminating them.

## 1. Recruitment

- Five evidence-synthesis researchers, ideally people who run literature
  reviews or evidence synthesis in one narrow field (D13).
- **At least 3 must be outside your own network.** Count a participant as
  "outside" only if you had no prior working or personal relationship with
  them; when unsure, record "inside" and recruit another.
- Channels: conference/workshop mailing lists, lab pages, public research
  groups, cold email to corresponding authors, open calls. No paid
  recruitment that selects for enthusiasm.
- Record for each participant: code/initials, role, affiliation,
  inside/outside network, how they were recruited, date.
- Do not recruit people who already know the product or the V0 hypotheses
  (they cannot be naive).

## 2. Scheduling and setup

- 30–40 minutes, quiet room, one interviewer.
- Read the consent note first (see the script). Get explicit consent before
  recording; otherwise notes only.
- Have a blank scoring sheet ready. Do not have the M7 gate table open in
  front of the participant.

## 3. Interviewing without leading

Leading usually enters through small words. Avoid:

- Naming a solution or a feature ("a tool that tracks retractions...").
- Presuppositions ("when a retraction breaks your notes, what do you do?").
- Rating questions ("how painful was it on a scale of 1–5?").
- Hypotheticals ("would you use...", "wouldn't it help if...").
- Summary that puts words in their mouth ("so you lost weeks, right?").

Prefer:

- Open questions about a specific past episode.
- "What happened next?" / "How did you find out?" / "How long did it take?"
- Echoing their exact words back as a question.
- Silence for three seconds after they finish.
- "Can you walk me through that?" instead of "why?"

If the participant asks about the product, use the redirect line in the
script; do not answer early.

## 4. Notes hygiene

- Write verbatim quotes for incident and cost evidence; paraphrase is
  allowed only around them.
- Separate **observed behaviour** from **interpretation**: keep a two-column
  note ("said/did" vs "my read").
- Anonymize: participant code only, no names or emails in the transcript;
  keep the identity map in a private file outside the repo.
- Do not edit a quote to sound cleaner; use `[...]` for elisions.
- Note anything that might be a leading question of your own, so the H2
  audit can discount it.
- Fill the scoring sheet within 10 minutes of the interview while memory is
  fresh; if that is impossible, within 24 hours and mark it delayed (a
  reliability risk the H2 audit should know about).

## 5. Scoring discipline (M7)

Pain is confirmed only from past behaviour that cost time or caused an
error. Examples that count:

- They re-checked a review by hand for weeks after a retraction.
- A conclusion they had written was wrong until a contradiction surfaced.
- They rebuilt a bibliography or re-read a paper because of a supersession.

Examples that do **not** count:

- "That sounds useful." / "I'd probably use that."
- A general opinion that the literature is hard to track.
- Politeness or enthusiasm.

When evidence is ambiguous, record the quote and mark NOT-PASSED; the audit
can revisit it against the transcript, but it cannot invent evidence.

## 6. Synthesis

Fill the synthesis table in the script (one row per participant), then:

- `M7 = PASSED / 5`; gate **≥ 3 of 5**.
- Check the network rule (≥ 3 outside).
- Check the question rule (core questions verbatim, before probes).
- Keep dissent: note participants who described the problem but no cost.
  They are NOT-PASSED and their quotes still matter for the next wedge.

## 7. What gets committed

- Transcripts/notes per participant under the repository path the project
  owner designates (default `docs/v0/interviews/`), anonymized.
- Filled scoring sheets and the synthesis table are evidence: commit them
  with a manifest (`validation-evidence/`) per the Ruling 31 rule.
- Never commit the identity map or raw recordings.
