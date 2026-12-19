# ADR-027: Host-class gates and macOS-dev/Linux-prod split (DEV-1)

Status: Accepted

## Context

Development runs on macOS where host-level Linux controls do not exist.

## Decision

Host-class gates [D]/[L]/[M] and macOS-dev/Linux-prod split (DEV-1).

## Consequences

[L] and [M] gates are delivered as scripts and runbooks and stay PENDING until the owner runs them.
