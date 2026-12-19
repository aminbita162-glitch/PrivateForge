# ADR-023: WORM digest of audit heads

Status: Accepted

## Context

A compromised host could rewrite audit chains.

## Decision

WORM digest of audit heads.

## Consequences

Chain heads are exported to write-once storage for later comparison.
