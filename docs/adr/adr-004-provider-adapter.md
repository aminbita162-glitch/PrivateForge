# ADR-004: Provider adapter as anti-corruption layer

Status: Accepted

## Context

Provider SDK types and API flavors change independently of the domain model.

## Decision

Provider adapter as anti-corruption layer; Responses API preferred, Chat Completions fallback via api_flavor; store=false always; contract tests.

## Consequences

Domain code sees provider-neutral events; SDK changes are absorbed in one module and caught by contract tests.
