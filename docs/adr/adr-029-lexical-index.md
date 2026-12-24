# ADR-029: SQLite FTS5 in memory as the lexical index

Status: Accepted

## Context

C9 needs a BM25 index that is built after unlock, lives in RAM only, takes at most 2 GB for 500,000
items and forgets a deleted item immediately. Phase 13 D2 names two candidates: Tantivy (tantivy-py)
and SQLite FTS5 in memory.

## Decision

SQLite FTS5 with an in-memory, contentless table (`app/services/rag/lexical.py`).

Measured with `scripts/bench_lexical.py` in the pinned Python container (Linux arm64, 2026-12-24).
Both engines got the same terms from the Persian analyzer; an item has 60 synthetic words.

| | SQLite FTS5 | Tantivy 0.27.0 |
| --- | --- | --- |
| Recall@6, 16 questions in Persian script | 0.875 | 0.875 |
| Recall@6, all 40 questions | 0.850 | 0.850 |
| Build of 500,000 items | 55 s | 45 s |
| Memory for 500,000 items | 184 MB | 193 MB |
| Question, p50 / p95, at 500,000 items | 219 / 271 ms | 4 / 6 ms |
| Question, p50 / p95, at 50,000 items | 20 / 25 ms | 0.4 / 0.6 ms |
| Removal of one item until it is not found | 0.1 ms | 111 ms |

The quality is the same. FTS5 is part of Python, so there is no new dependency, a removal is
effective with the statement itself, and `max_page_count` is a hard limit for the memory.

## Consequences

Questions are slower than with Tantivy. At the target size of C9 this adds about a quarter of a
second to an answer; at the size of a normal single-owner installation it is not noticeable. The
search runs in a thread, so it does not block other requests. When the limit is reached, the index
keeps titles only and retrieval uses the vectors (C9 fallback).
