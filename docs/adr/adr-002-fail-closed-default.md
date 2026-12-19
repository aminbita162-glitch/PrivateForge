# ADR-002: Fail-closed default

Status: Accepted

## Context

Ambiguous states (errors, timeouts, inconsistent classification) must not leak data.

## Decision

Fail-closed is the default for every ambiguity.

## Consequences

Errors block external sends; availability of the external provider is traded for confidentiality.
