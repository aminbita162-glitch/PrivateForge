# ADR-003: Separate egress gateway

Status: Accepted

## Context

The backend must reach exactly one external destination and nothing else.

## Decision

Separate Egress Gateway (Squid) + Unbound + host nftables; backend has no direct internet route; application layer decides sensitivity, network layer decides destination/identity.

## Consequences

Three extra moving parts (proxy, resolver, host rules); network controls never depend on content inside CONNECT tunnels.
