# ADR-028: spaCy model for English names

Status: Accepted

## Context

Phase 9 D1 names two candidates and one rule: use `en_core_web_md` unless its recall of PII
names is below 90%. Measured with `pfctl redact-eval` on the same generated corpora:

| Model | PII name recall | Precision | Size on disk |
| --- | --- | --- | --- |
| en_core_web_md 3.8.0 | 94.2% | 100.0% | 54 MB |
| en_core_web_lg 3.8.0 | 94.2% | 99.8% | 430 MB |

All misses of both models are Persian names, which the gazetteer handles, not the model. With other
generator seeds the name recall of the small model ranged from 88.3% to 98.3% for the same reason, so
the larger model would not raise it.

## Decision

`en_core_web_md` 3.8.0, pinned by SHA-256 in `infra/models.lock`, copied into the images at build time.

## Consequences

Smaller images and faster worker starts. The model only reports persons; organisations and places
are not masked by it. The comparison must be repeated when the corpora get real-world samples.
