# ADR-023: WORM digest of audit heads

Status: Accepted

## Context

A compromised host could rewrite audit chains.

## Decision

WORM digest of audit heads.

## Consequences

Chain heads are exported to write-once storage for later comparison.

## Implementation (Phase 16)

One JSON line a day in `/var/lib/pf-worm/heads.log` with `chattr +a` (Linux). The comparison accepts a
missing row only if a checkpoint covers it and the row was old enough for retention, so a forged
checkpoint does not hide a removal. Rows younger than the last line are not covered, and root can
take the attribute away: the script refuses such a file, and a copy elsewhere is advised.
