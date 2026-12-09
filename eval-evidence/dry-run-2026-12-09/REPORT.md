# Eval report - dry-run-2026-12-09

- Mode: **dry-run**
- Created: 2026-12-09T07:08:47Z
- Git commit: `2d66527df302bc412e8d168e5ed524bf86a4dce6`

## Accuracy by arm

| Arm | Passed | n | Rate | 95% bootstrap |
| --- | ---: | ---: | ---: | --- |
| compile | 3 | 4 | 0.7500 | 0.2500-1.0000 |
| rag | 4 | 4 | 1.0000 | 1.0000-1.0000 |

## Paired difference (compile minus RAG)

- **M1** (multi-hop + contradiction): +0.0000 (L=+0.0000, U=+0.0000; n=1)
- **M1 including aggregation** (the protocol's full 90-question outcome mix): +0.0000 (L=+0.0000, U=+0.0000; n=1)
- **M2** (single-hop): -0.5000 (L=-1.0000, U=+0.0000; n=2)
- Overall: -0.2500 (L=-0.7500, U=+0.0000; n=4)
- Sensitivity excluding compile-key-biased ids (0): M1 +0.0000 (L=+0.0000, U=+0.0000; n=1), M2 -0.5000 (L=-1.0000, U=+0.0000; n=2)
- Paired questions: 4 (excluded for missing answers: 0)
- Decision row from M1: **PARITY**
- Override: M2 override: L below -5 points turns PROCEED into PIVOT

### Per bucket

| Bucket | n | compile | rag | paired diff |
| --- | ---: | ---: | ---: | --- |
| multi-hop | 1 | 1 | 1 | +0.0000 (L=+0.0000, U=+0.0000; n=1) |
| single-hop | 2 | 1 | 2 | -0.5000 (L=-1.0000, U=+0.0000; n=2) |
| unanswerable | 1 | 1 | 1 | +0.0000 (L=+0.0000, U=+0.0000; n=1) |

## M3a - anchor validity (arm-appropriate)

- **compile**: 3/3 citing answers verified (1.0000); 3/3 cited passages anchored
- **rag**: 3/3 citing answers verified (1.0000); 3/3 cited passages anchored

## Cost

- Shadow cost total: $0.00000000
- Metered calls: 11
- Budget cap: $1.0 (stopped: False)

## Fairness

- Both arms answer the same four dry-run questions with the same answer model and meter.
- The baseline sees raw chunks only; the compile arm is scripted (no engine in dry run).
- Per-question arm order is seeded and recorded in the run summary.
- New answers are graded in strict mode (answer-only content matching, exact numeric boundaries).
- Strawman check: probe `applied` dense-only recall@5=True, hybrid recall@5=True

## Limitations

- Dry run: the compile arm is scripted, not the real engine (which needs a compiled DB).
- FakeEmbedder vectors are hash-based, not semantic; retrieval quality is not measured here.
- The dry-run corpus is two short channels, not the frozen V0 corpus.

Manifest mode: **strict** (strict requires staged, git-tracked paths).
