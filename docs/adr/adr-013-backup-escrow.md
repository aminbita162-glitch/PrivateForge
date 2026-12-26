# ADR-013: Backup escrow

Status: Accepted

## Context

Backups must be restorable if the primary credentials are lost.

## Decision

Backup escrow (separate backup password; paper + USB).

## Consequences

Escrow material is stored offline by the owner.

## Implementation (Phase 16)

restic 0.20 with a random password of its own; its containers have no network. The escrow text has
the password, the KEK and check digits, so that a typing error is told apart from a wrong secret. The
settings keep the confirmation of the owner; a new KEK or a new password takes it back. OD-9 (type of
the offsite target) and OD-11 (Shamir) are open: until then the second copy goes to a directory of
the host, and splitting the escrow is a manual procedure (RB-10).
