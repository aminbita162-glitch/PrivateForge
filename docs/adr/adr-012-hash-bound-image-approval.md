# ADR-012: Hash-bound single-use image approval

Status: Accepted

## Context

An approved image could be swapped before sending.

## Decision

Hash-bound single-use image approval.

## Consequences

Approval binds to the sanitized image SHA-256; mismatch or reuse is rejected.
