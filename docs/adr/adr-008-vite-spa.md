# ADR-008: Vite SPA instead of Next.js

Status: Accepted

## Context

A strict CSP without nonces is required.

## Decision

Vite SPA instead of Next.js (strict CSP without nonces).

## Consequences

No server-side rendering; static assets are served by Caddy.
