# ADR-005: Irreversible secret masking, reversible PII pseudonyms

Status: Accepted

## Context

Secrets and personal data need different handling: secrets are never needed back, PII must be restored in answers.

## Decision

Irreversible masking of secrets at ingress; reversible pseudonyms for PII.

## Consequences

Original secrets are never stored; PII mappings are stored encrypted per conversation.
