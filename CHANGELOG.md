# Changelog

A summary of the commits (Conventional Commits) by version. Details: `docs/progress.md` for the phases,
`docs/KNOWN_GAPS.md` for what is open.

## 1.0.0-rc1 (2026-12-26)

First release candidate. Every automated gate is PASS; the gates of the owner are listed in
`docs/OWNER_VERIFICATION.md`. `v1.0.0` follows when they are PASS as well.

### Features

- **Chat**: conversations with branches, streaming that survives a lost connection, stop, regenerate,
  edit, search, model profiles, titles and summaries by the local model, temporary chats without a
  trace in the database.
- **Privacy**: three levels of sensitivity, irreversible masking of secrets, reversible pseudonyms,
  exact preview of what is sent, approval of pictures bound to their hash, attestation of every send,
  watchlist, honeytokens, coding profile. LOCAL_ONLY never builds a client for the provider.
- **Security**: envelope encryption with a key per conversation, crypto-shredding, Argon2id, TOTP,
  sessions with rotation, re-authentication, dual control with an offline key, chained audit logs with an
  external append-only digest.
- **Files and knowledge**: PDF, DOCX, XLSX and pictures in a sandbox, two OCR engines, projects, memory,
  hybrid search with citations, import of repositories.
- **Voice**: dictation and reading aloud with local models only.
- **Operations**: one way out through an authenticated gateway, budget circuit breaker, alerts, metrics,
  encrypted backups with escrow and drill, rotation of keys, export and import, retention.
- **Release**: SBOMs, signed statement, `scripts/deploy.sh` that refuses what is not proven, a report of all
  gates, runbooks RB-01 to RB-13.

### Fixes since phase 16

- A lost database answers 503 at once and comes back by itself; before, some requests waited or
  ended with 500.
- A full volume answers 507 and leaves no row without a file.
- Answers that a crash left open are finished at the next start, not only when somebody opens them.
- A label before a label hid a password from the redactor.
- Damaged archives ended in a server error instead of a refusal.
- The stream parser of the browser ended a frame early when the network cut a CRLF in two.
- The worker waits for a lost database and repeats jobs after a volume failure.
- A session from the future ends after the clock was set back.
- A long conversation got slower with every question, because the redactor read all earlier turns
  again. Each turn is now read once, and an answer right after its end.
- Many questions at once looked like a stuck redactor: both of its processes were ended, and every
  question was refused until new ones had started. The time limit now starts with the work.
- The web server became unhealthy after 20 minutes: its health check left processes behind until the
  limit was reached.
- The external provider can be switched on in `.env` instead of in a tracked file.

### Tests

- Chaos suite CH-1 to CH-11, load and soak test, fuzzing, mutation gates for privacy and crypto, ZAP,
  Semgrep, Bandit, Trivy on the images and Grype on the SBOMs.
