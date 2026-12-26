# Runbooks

What to do, step by step, when something has to be done or has gone wrong. Commands run in the checkout
on the host. The alerts of `docs/operations.md` section 4 name the runbook that belongs to them.

| ID | Title | Use it when |
| --- | --- | --- |
| RB-01 | [OpenAI key rotation](rb-01-openai-key-rotation.md) | First key, every 6 months, `PROVIDER_AUTH` |
| RB-02 | [Suspected compromise](rb-02-suspected-compromise.md) | Something happened that nobody of you did |
| RB-03 | [Deploy/rollback](rb-03-deploy-rollback.md) | New release, signing key, findings in images |
| RB-04 | [Restore](rb-04-restore.md) | Lost disk or host, damaged data, monthly drill |
| RB-05 | [KEK/DEK rotation](rb-05-key-rotation.md) | A key was seen, `KEY_USES_HIGH` |
| RB-06 | [Offline TOTP reset](rb-06-totp-reset.md) | Lost authenticator without recovery codes |
| RB-07 | [Egress maintenance](rb-07-egress-maintenance.md) | Firewall, proxy password, model download, gateway failure |
| RB-08 | [Disk full](rb-08-disk-full.md) | `DISK_FULL`, uploads answer 507 |
| RB-09 | [Purge/export](rb-09-purge-export.md) | Delete or carry away content |
| RB-10 | [Escrow/break-glass drill](rb-10-escrow-dual-control.md) | First setup, protected operations, every 6 months |
| RB-11 | [Budget breaker trip](rb-11-budget-breaker.md) | `BUDGET_*`, `CIRCUIT_OPEN` |
| RB-12 | [Audit/WORM mismatch](rb-12-audit-worm-mismatch.md) | `AUDIT_CHAIN_MISMATCH` |
| RB-13 | [STT/TTS failure](rb-13-voice-failure.md) | Dictation or reading aloud does not work |
