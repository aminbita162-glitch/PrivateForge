# ADR-017: Dual-control lite

Status: Accepted

## Context

Destructive operations by a single owner need a safeguard.

## Decision

Dual-control lite (cooldown + escrow signature).

## Consequences

Destructive operations are delayed and require an escrow signature.

## Implementation (Phase 16)

Requests wait 24 hours and expire 7 days later. The signature is minisign (Ed25519) over a line with
id, kind, hash of the parameters and nonce, and it is checked again when the authorization is spent,
once. The table keeps only the hash of the parameters. Break-glass needs the KEK, works on the host
only and raises an alert. The host scripts for KEK, escrow and backup policy spend the same
authorizations; the backup compares its policy with the approved one before it removes anything.
