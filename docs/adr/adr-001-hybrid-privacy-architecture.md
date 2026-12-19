# ADR-001: Hybrid privacy architecture

Status: Accepted

## Context

The product uses a cloud LLM provider while all owner data must stay under owner control.

## Decision

Hybrid privacy architecture: local storage + gateway + LOCAL_ONLY.

## Consequences

Persistent data never leaves the host; what is sent is reduced by the Privacy Gateway; LOCAL_ONLY allows zero transmission.
