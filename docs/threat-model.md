# Threat model (STRIDE)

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
| Elevation of privilege | A crafted document or picture runs code in the worker | Parsing in a sandbox process with limits and without keys; the worker has no way out; fuzzing of every parser (C8, `scripts/fuzz.sh`) |
| Tampering | Another image, dependency or release than the reviewed one | Pins by digest and hash, builds without a network, signed statement, `deploy.sh` refuses everything else (ADR-025, G43) |
| Tampering | One person or one stolen session destroys or exports everything | Dual control: 24 hours and a signature of an offline key (ADR-017, G42) |
| Repudiation | History rewritten by somebody with the rights of the database owner | External append-only digest (ADR-023, G38) |
| Denial of service | A part of the system fails | Every part fails alone and comes back by itself (CH-1 to CH-11, `tests/chaos`) |
| Information disclosure | A model follows instructions inside of a document | Retrieved text is marked as data; the model has no tools and nothing happens by itself (A9) |

## Trust boundaries

1. **Browser and Caddy**: VPN and TLS. Everything from the browser is untrusted input.
2. **Caddy and backend**: internal network. The backend alone decides about access and sensitivity.
3. **Backend and provider**: the only way out. Text passes the Privacy Gateway, the audit and the
   egress gateway, in this order. What has passed is outside of every control here.
4. **Worker and files**: uploads are hostile until they are parsed in the sandbox.
5. **Host**: root on the host and the engine see the memory of every container. Nothing in this
   repository protects against them; the offline keys (operations, signatures) and the external digest
   limit what they can do unseen.

## Residual risks

What stays after all controls. The owner accepts these with the release (docs/OWNER_VERIFICATION.md).

| ID | Risk | Why it stays | What limits it |
| --- | --- | --- | --- |
| RR-01 | The embeddings in pgvector are not encrypted by the application. Vectors allow a rough reconstruction of what a text is about. | The index must compare them inside of the database | Disk encryption (L-04), encrypted backups, no port of the database; a purge deletes them with the document |
| RR-02 | Deleted content is in older backups for up to 12 months. | Snapshots are not changed after they are made | They are encrypted twice; RB-09 section 5 ends it earlier (KG-052) |
| RR-03 | What the provider keeps, and for how long, is decided there. `store=false` is a request, not a proof; data kept to detect abuse is not covered by it. | A foreign system | Masking and pseudonyms before every send, preview, LOCAL_ONLY; settings of the account (RB-01) |
| RR-04 | Text in very poor pictures is not read reliably. | Limits of text recognition | Such a picture is blocked, not guessed (UNRELIABLE). A misread secret in a picture that looks good can stay visible: the person who approves it is the last check (KG-044) |
| RR-05 | The redactor does not find everything: names in free text about 96 %, secrets without a known form and without context less. | Recognition is statistical | Default SENSITIVE, watchlist, preview, LOCAL_ONLY for everything that must never leave (KG-034) |
| RR-06 | The content of a conversation says who it is about, even without names. | Pseudonyms do not change the subject | LOCAL_ONLY |
| RR-07 | Keys and open texts are in the memory of the backend while it is unlocked, also the words of the search index and the findings of the redactor in recent turns. | It has to work with them | Attended unlock (OD-6), a host for nothing else, locking by a restart; what belongs to a deleted conversation is dropped at once |
| RR-08 | With the key file on the same host, a stolen running host is an open host. | Unattended start after a power cut | Disk encryption, attended unlock (OD-6), escrow somewhere else |
| RR-09 | The superuser and both roles of the database share one password. | One secret in C1.5 | The superuser has no login over the network (KG-006) |
| RR-10 | A flaw in Docker, the kernel or a pinned package that nobody knows yet. | Foreign code | No root, no capabilities, read-only roots, internal networks; daily scans, `scripts/image_freshness.sh` |
| RR-11 | Known flaws in the images that no update removes: in packages of the base system, in Go inside of `age`, in ffmpeg inside of OpenCV (KG-053). | Their makers have not released a fixed package | Listed by `scripts/attest.sh report`; every one needs a waiver before a deployment |
| RR-12 | Whoever steals the unlocked device of the owner has the session until it ends. | A session is a session | A new token every 15 minutes, 30 minutes without use, 7 days at most, authentication again before everything dangerous, RB-02 |
