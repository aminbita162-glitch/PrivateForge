# ADR-026: Single backend process (DEV-5)

Status: Accepted

## Context

The design keeps authoritative in-memory state (KEK, limits, index, temporary chats).

## Decision

Single backend process (DEV-5).

## Consequences

Exactly one uvicorn process; a test asserts workers == 1.
