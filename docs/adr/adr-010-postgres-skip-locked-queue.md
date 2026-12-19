# ADR-010: PostgreSQL SKIP LOCKED queue

Status: Accepted

## Context

Background jobs need a queue; principle P5 limits services.

## Decision

PostgreSQL SKIP LOCKED queue instead of Redis.

## Consequences

One service fewer; queue throughput is bounded by the database.
