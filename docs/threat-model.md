# Threat model (short STRIDE, from PART B3 and C7 facts)

Principles: P1 fail-closed; P2 least privilege and least network; P3 every claim
has an executable gate; P4 no third-party runtime services; P7 nothing sensitive
in logs, errors, URLs, metrics or log backups.

| STRIDE | Threat | Control (spec reference) |
| --- | --- | --- |
| Spoofing | Session or login takeover | Argon2id, TOTP with replay prevention, __Host- cookies, re-auth scopes (C4) |
| Tampering | Ciphertext moved or modified between rows/columns | AES-256-GCM with AAD bound to table, column, row id, dek id (C3) |
| Tampering | Sanitized image swapped after approval | Hash-bound single-use approval; SHA-256 recomputed at send time, mismatch => 409 (C8) |
| Repudiation | Undetected change of audit history | Hash-chained audit_log, proof-of-redaction attestation chain (C4, C7.1) |
| Information disclosure | Secrets sent to the provider | Irreversible masking of Class S at API ingress before storage/logging/preview (C7) |
| Information disclosure | PII sent to the provider | Reversible pseudonyms <KIND_n>, mapping encrypted per conversation (C7) |
| Information disclosure | LOCAL_ONLY content leaving the host | Provider not constructed for LOCAL_ONLY; network egress allowlist (C7, B8) |
| Information disclosure | Recordings or read text reach a third party or stay behind | Local services without egress; browser speech recognition fails the build; only voices marked as local; sound in memory and tmpfs only, checked by a scan (ADR-015, G37) |
| Information disclosure | A spoken secret is stored | The transcript passes the masking of Class S before it is shown (C7, Phase 14 D2) |
| Information disclosure | Data at rest readable | Local encrypted storage, envelope encryption, crypto-shred (C3) |
| Information disclosure | Sensitive values in logs/errors | Scrubbed structured logs; errors never echo input (R-063, R-066) |
| Denial of service | Redactor hang or overload | 2 s timeout in a warm pool; timeout => deny external send (C7 fail-closed table) |
| Denial of service | Cost runaway | Budget circuit breaker with burn-rate and loop trips (C6) |
| Elevation of privilege | Container escape or lateral movement | cap_drop ALL, no-new-privileges, read-only roots, internal networks (C1.5) |
