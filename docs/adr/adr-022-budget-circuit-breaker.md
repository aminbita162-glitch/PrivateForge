# ADR-022: Budget circuit breaker

Status: Accepted

## Context

Provider costs can run away through loops or bursts.

## Decision

Budget circuit breaker.

## Consequences

OpenAI profiles open-circuit on budget, burn-rate or loop trips; local continues.
