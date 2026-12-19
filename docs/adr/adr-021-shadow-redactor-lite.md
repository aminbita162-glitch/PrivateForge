# ADR-021: Shadow redactor (lite)

Status: Accepted

## Context

Candidate rulesets need evaluation on real traffic without risk.

## Decision

Shadow redactor (lite).

## Consequences

Only count differences and keyed fingerprints are emitted; never on the decision path.
