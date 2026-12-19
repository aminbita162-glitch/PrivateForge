# ADR-019: Proof-of-redaction attestation chain

Status: Accepted

## Context

The owner needs evidence of what was sent under which ruleset.

## Decision

Proof-of-redaction attestation chain.

## Consequences

Each egress record carries an HMAC attestation chained to the previous one.
