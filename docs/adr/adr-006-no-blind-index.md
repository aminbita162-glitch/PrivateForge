# ADR-006: No blind index

Status: Accepted

## Context

Searching encrypted content needs an index without leaking plaintext to disk.

## Decision

No blind index; in-memory lexical index built after unlock + pgvector.

## Consequences

Lexical search is available only after unlock and is rebuilt at start; RAM bounds apply.
