# ADR-009: Mermaid/KaTeX disabled by default

Status: Accepted

## Context

Diagram and math renderers expand the XSS and CSP surface.

## Decision

Mermaid/KaTeX disabled by default; sandboxed iframe only via future ADR.

## Consequences

No diagram/math rendering in Release 1 unless a later ADR enables it.
