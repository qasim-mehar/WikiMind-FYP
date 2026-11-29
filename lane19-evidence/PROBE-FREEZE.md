# Lane 19 — probe set freeze

`probes.json` is frozen before any baseline answer is generated. Its SHA-256 at freeze time:

```text
07f2dc39a6c0333397677a5098da9cf015de6e8582388e39b64c4473e09a7aa4  lane19-evidence/probes.json
```

16 questions: 4 single-hop controls, 6 multi-hop, 4 numeric-aggregation, 2
unanswerable sufficiency checks. Gold answers were derived by hand from the six
fictional source documents and cross-checked against the 62 distilled claims
before the freeze; no answer was adjusted after seeing any model output.

Pre-baseline correction (no answers had been generated): R16's `forbid` regex was
changed from `calibrated in 2024` to
`(Orion-7|Vega-3|Lyra-5|Helios-2).{0,40}2024`, because the original pattern would
also have rejected a correct answer that plainly states no spectrometer was
calibrated in 2024. The digest above is the corrected, frozen value.

This probe set measures a **before/after self-contained comparison on the
fictional sandbox only**. It is NOT comparable to the sealed Lane 14 exam.
