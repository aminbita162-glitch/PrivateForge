# ADR-007: Per-conversation DEK with versions

Status: Accepted

## Context

Deleting a conversation must make its data unrecoverable; keys must rotate.

## Decision

Per-conversation DEK with versions; envelope encryption; crypto-shred.

## Consequences

Deleting key rows shreds ciphertext; reads support multiple key versions during rotation.
