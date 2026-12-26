# Verify-at-build items and host-class gates

Gate classes (PART B4): [D] automated in DEV/CI; [L] needs a real Linux host,
run by the owner from the provided scripts; [M] manual owner verification.
[L] and [M] items stay PENDING here, with exact owner instructions, until run.
In which order, with what expected output: `docs/OWNER_VERIFICATION.md`. To record a result, let the
cell "Status" begin with `PASS` and the date; `scripts/check_all.sh` reads it from there.

| ID | Item | Closing phase | Status | Result / evidence |
| --- | --- | --- | --- | --- |
| V1 | Owner definition (2026-12-20): all base images are pinned by digest in `infra/IMAGES.lock` and verifiable with `docker manifest inspect`. | 3 (recorded), 4 (automated) | PASS [D] | `infra/IMAGES.lock` pins every image by multi-arch index digest; `tests/infra/test_compose_policy.py` asserts every compose image reference and Dockerfile base matches the lock; `scripts/verify_images.sh` verifies each pin resolves via `docker manifest inspect` and serves linux/amd64 + linux/arm64 (CI job deps-audit, step verify-images). |
| V2 | nftables bridge/interface names match the ruleset (C1.3) | 3 | PASS [D]; L re-check PENDING | CI job `net`: bridges br-pf-pub/web/data/llm/egin/out exist; E11/E13/E17 drop counters of `inet pf` increase, so the `br-pf-*` iifname matches work. PROD host: `sudo scripts/check_nft_persist.sh` (row L-03). |
| V3 | Squid build accepts the generated password hash format (C1.1) | 3 | PASS | Squid 6.13 (Debian 6.13-2+deb13u4) `basic_ncsa_auth` accepts the htpasswd bcrypt line (`$2y$`, cost 10) from render_secrets.sh: E3 tunnel established, E12 wrong/no credentials => 407. No format change needed. |
| V4 | Owner definition (2026-12-20): `scripts/render_secrets.sh` creates secret files with correct ownership and permissions (group 10100, mode 0440). | 3 (recorded), 4 (automated) | PASS [D] | `tests/infra/test_scripts.sh` self-tests the render (mode 0440 and group set on Linux); `scripts/check_secret_files.sh` asserts group 10100 and mode 0440 on the live `run/secrets` tree (Linux, CI job net step net-db; on macOS only the mode is asserted, C1.5 documented DEV relaxation). |
| V5 | Unbound resolves api.openai.com incl. CNAME chains under the refuse zone (C1.2) | 3 | PASS | Unbound 1.26.3, refuse zone kept: query from 172.31.0.2 for api.openai.com => NOERROR, 2 A records, no CNAME in the answer at verification time (2026-12-20, DEV and CI); example.com => REFUSED; non-allowed client => REFUSED; ADD-24 log check PASS. C1.2 fallback NOT applied, no ADR-003 addendum. A future CNAME is resolved inside Unbound (transparent zone), the client query name stays api.openai.com. |
| V6 | Owner definition (2026-12-20): nftables rules in `infra/nft/pf.nft` load successfully and the drop counter increases in tests. | 3 | PASS [D] | Phase 3 main CI (job `net`, [run 50573171768](https://github.com/aminbita162-glitch/PrivateForge/actions/runs/50573171768)): rendered ruleset passes `nft -c` and loads with `nft -f`; E11/E13/E17 prove the drop counters of table `inet pf` increase. |
| V7 | Owner definition (2026-12-20): Caddy listens on internal port 8443, serves the security headers from C1.4, and completes a TLS handshake. | 3 | PASS [D] | Phase 3 main CI (job `net`, [run 50573171768](https://github.com/aminbita162-glitch/PrivateForge/actions/runs/50573171768)): smoke test through the published port verifies the TLS handshake against the internal CA, the exact C10 CSP and every C1.4 header; compose policy test asserts the only published port is `${PF_VPN_BIND_IP}:443->8443`. |
| V8 | No item: the directive names V1 to V14, but no part of it says what V8 is (searched completely in Phase 17, KG-002) | 17 | NOT DEFINED | Nothing to verify. The owner can still give it a meaning; then it becomes a row like the others. |
| V9 | SDK stream event mapping verified by fixtures against the installed SDK (C12) | 7 | PASS [D] fixtures; PENDING [M] real API (row M-01) | openai 3.63.0: synthetic fixtures for both API flavors are parsed by the SDK itself over loopback HTTP and mapped by the adapter (`backend/tests/providers/test_openai_adapter.py`). |
| V10 | Dictation and reading aloud in the owner's own browsers [M] (the phase text names V10 without a definition, KG-047) | 14 | PENDING | Start the stack and the voice profile (RB-13 section 1). In every browser in use: dictate one English and one Persian sentence by click and by holding the button, correct the text, send it, let the answer be read aloud and stop it. Then run `scripts/audio_scan.sh` (last line `audio scan: PASS`). Record browser, version and result here. |
| V11 | Secrets in real screenshots of the owner are hidden or the picture is blocked [M] | 12 | PENDING | Put 20 or more own screenshots into a directory outside of the repository, build the images (`scripts/up.sh`), run `scripts/ocr_owner_check.sh IN_DIR OUT_DIR` and look at every picture in OUT_DIR: no secret may be readable. Delete OUT_DIR; record date, number of pictures and verdict here. The script has no network and prints no text of the pictures. |
| V12 | No item, like V8 (KG-002) | 17 | NOT DEFINED | Nothing to verify. |
| V13 | RAM of the lexical index with 500,000 synthetic items (Phase 13 D2; C9 target < 2 GB) | 13 | PASS [D] | 184 MB resident growth, 208 MB process peak, built in 55 s, question p50 219 ms (Linux arm64 container, 2026-12-24). Repeat: `PYTHONPATH=backend:tests/corpora python scripts/bench_lexical.py --engine fts5 --items 500000`. Comparison with Tantivy: ADR-029. |
| V14 | Restore on different hardware (Phase 16 D3, G24, A7) [M] | 16 | PENDING | The small drill runs in CI (job `restore-drill`). On a second machine: install the container engine, `git`, `jq`, `openssl` and `htpasswd`, clone the repository at the commit in use, connect the disk with the backups, `export PF_VPN_BIND_IP=127.0.0.1 PF_BACKUP_DIR=<directory>`, then `scripts/restore_drill.sh --escrow -` (Linux: as root) and type the escrow from paper. Expected last line: `PASS: restore_drill` with `seconds` of 1800 or less. Record date, machine, size of the repository and that line here. |

## Phase 3 verification notes (red-risk items of the phase text)

| Item | Result |
| --- | --- |
| Unbound port 53 as non-root | `sysctls: net.ipv4.ip_unprivileged_port_start: 0` accepted by Docker 29.5 (Desktop, arm64) and by the CI runner's Docker; unbound runs as 101:102 with cap_drop ALL (DEV-14). |
| Read-only containers, writable paths | tmpfs: caddy `/config` `/data` (uid 1000), squid `/var/run/squid` `/var/spool/squid` (uid 13), unbound `/run` (uid 101), worker `/run/pf-worker` (uid 10002), postgres `/run/pf-tls` `/var/run/postgresql` (uid 999); `/tmp` everywhere. Squid needs uid-owned tmpfs (pid file). |
| Squid password file hash format | V3. |
| Network at build time only | apt (Debian archive) and pip (PyPI wheels, `--require-hashes`) run during image builds; runtime containers have no route except egress-gateway/unbound via net_egress_out (E1-E17). |
| nft scope | Every drop rule matches `br-pf-*` (or `ct status dnat` + dport 8443); the runner keeps its connectivity (later CI steps and artifact upload succeed). |
| Docker embedded DNS on internal networks | Containers attached only to internal networks get no external resolution (E7, E16). |

## Phase 9 verification notes

| Item | Result |
| --- | --- |
| Redaction metrics (A8, G17, G18, G41, ADD-23) | `scripts/backend.sh redact-eval`, 1938 generated texts: secrets recall 100%, structured IDs 100%, names and addresses 96.5% (names 94.2%), precision 100%; coding corpus recall 100%, precision 100%; adversarial unicode recall 100%. Eight other generator seeds also met every threshold; there the names-and-addresses recall ranged from 93.0% to 99.0% and the recall of names alone from 88.3% to 98.3%. Limits of these numbers: KG-034. |
| Mutation score of the privacy package (ADD-19) | One run of `scripts/mutation.sh` with mutmut 3.10.0 on 2026-12-23: 1160 of 1499 mutants killed = 77.4% (threshold 60%); 254 survived, 84 without a test (mostly `pool.py`, whose worker processes the tool cannot observe). |
| ReDoS gate (ADD-22) | Every rule finishes within 2 s on 51 repeated patterns of 50,000 characters (`test_redos.py`). |
| Wheels | spaCy, Presidio and all other locked packages have wheels for x86_64 and aarch64 (`scripts/verify_wheels.sh`). |

## Phase 10 verification notes

| Item | Result |
| --- | --- |
| Overhead with the production redactor (A1) | `overhead_bench` with two worker processes and the language model, DEV host, 2026-12-23: first token p50 62.0 ms, p95 99.2 ms, cold 30.9 ms (before Phase 10 the bench had no redactor). The strict bound is 150 ms (M-02). |
| Backend memory | 817 MiB idle with the two redactor workers (about 370 MiB each); limit 1536 MiB (KG-010). |
| Preview equals payload (G19) | The SHA-256 of the text shown in the browser, of the preview route, of the audit row and of the recorded payload are the same. |
| Reconciliation | Equal counts pass; one surplus row and one unrecorded tunnel are both reported (exit 1 and an ALERT line). |
| Canary | 0 hits; with a redactor that finds nothing it reports the payload and opens the circuit. |

## Phase 11 verification notes

| Item | Result |
| --- | --- |
| Capture filter (A3) | `ip and (host <every address of the project containers>) and not (dst net 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 or 127.0.0.0/8)` on all interfaces. Not part of it, because no project container takes part: VPN and SSH management traffic of the host, and the runner's own traffic (apt, actions). |
| Positive control | The provider mock has the address 203.0.113.10 (documentation range, not private), so the permitted SENSITIVE send passes the same filter and must be seen; otherwise the test fails. Nothing leaves the host. |
| CH-5 | The model server is killed during the capture: PROVIDER_UNAVAILABLE, 0 packets, 0 requests at the provider mock, no new `egress_audit` row. |

## Phase 13 verification notes

| Item | Result |
| --- | --- |
| Recall@6 (C9, D10) | Synthetic golden set, 40 questions of which 16 in Persian script: 1.000 with bge-m3 through the hybrid search (`scripts/rag_eval.sh`, 2026-12-24; nightly from now on). The push pipeline checks >= 0.8 with the fake model. |
| Memory of the worker with the real model | `rag_limits.py` with the limits of the service: PASS, peak 962 MB with file cache of 1073 MB. With the weights inside of the model file the same check fails (process killed), see ADR-030. |
| Temporary Chat gate | Only `egress_audit`, `usage_ledger` and `budget_state` get rows, none with content or an id of the chat, and no file is left after the end (`tests/chat/test_temporary_sql.py`). |
| Canary (G03) | 10 values, projects and documents of an imported repository included: 0 hits in dump, logs and volume. |

## Phase 14 verification notes

| Item | Result |
| --- | --- |
| No way out for stt and tts (E16) | `tests/net/egress_test.sh --require-voice`: no DNS answer, no direct connection, no proxy, for both services; job `net`. A service that does not run fails the test. |
| No sound is stored (G37, V-A4) | `scripts/audio_scan.sh` after the whole browser suite: dump, volumes, logs of all services and the tmpfs of backend, stt and tts hold no WebM, MP4, WAV, Ogg or Opus data; 8 of 8 planted samples are found in each place first. Job `e2e`. |
| Spoken secrets | A synthetic transcript with every secret format of the test set reaches the browser masked (`backend/tests/voice/test_routes.py`), also through the real HTTP layers (`tests/chat/test_voice_sql.py`) and in the browser (`13-voice.spec.ts`). |
| Real models on synthetic speech | `scripts/voice_eval.sh`, 2026-12-25, limits of the services, Linux arm64 container, model `small`: English word error rate 0.017 and real time factor 0.16, Persian 0.645 and 0.26. Every night from now on. The nightly run of that day failed with 0.629 for Persian (bound 0.6). Since then the speech of the benchmark is repeatable and the default model is `large-v3-turbo` (ADR-031): Persian 0.306 and 0.32, English 0.034 and 0.43. |
| Browser speech recognition | `scripts/check_bundle_speech.mjs` in the step `bundle-test`: no occurrence in 16 files. |

## Phase 15 verification notes

| Item | Result |
| --- | --- |
| No content in logs (A6, G25) | `scripts/log_canary.sh` after the whole browser suite: the values that `15-log-canary.spec.ts` sends through every kind of input are in no log of a container and not in the log volume of Squid; the requests that carried them are found first. Job `e2e`. |
| Alerts (G26) | Every code has a simulation (`test_alerts.py`; a code without one fails). On the running stack `tests/net/alerts_test.sh` plants five events and finds them in the state of the backend, in `run/alerts.log` and at the command of the owner, once each; they end again. Job `net`. |
| Metrics (S-metrics) | `/metrics` through Caddy is 404, on the internal network it answers. `scripts/net.sh observe`: Prometheus and Loki have the numbers and logs, Grafana reads both, nobody can log in, and all three have no DNS, no direct connection and no proxy. Job `net`. |
| Egress audit without content (G21, re-run) | `backend/tests/privacy/test_gateway.py` and `tests/chat/test_privacy_sql.py` run with every push. |
| Retention (D5) | Both chains verify from their checkpoints after a deletion, also while it runs; the application role cannot delete (`tests/chat/test_retention_sql.py`). |

## Host-class gates ([L] / [M])

| ID | Gate | Phase | Status | Owner instructions |
| --- | --- | --- | --- | --- |
| L-03 | nftables ruleset persists across reboot and loads after Docker (C1.3 note 4, G07 L re-run) | 3 | PENDING | On the Linux host: follow RB-07 section 2, reboot, start the stack, run `sudo scripts/check_nft_persist.sh` (all PASS) and `tests/net/egress_test.sh --require-linux`; record the output here. |
| L-04 | Disk encryption of the PROD host (G08 LUKS part; the envelope-encryption part is CI-verified via net-canary) | 5, 16 | PENDING | On the production host: enable LUKS full-disk encryption (or verify it is active) on the disk holding `pf_pg_data`, the compose volumes and backups; record the evidence (e.g. `lsblk -f` output and the LUKS header status) here. Backup escrow and restore are exercised in Phase 16. |
| L-06 | LOCAL_ONLY emits nothing on the real host (A3, G05; L re-run) | 11 | PENDING | CI runs the capture for real (job `local-only`). On the Linux host, with no `pf` stack and no `pf` volumes of a production install present (use a test host or run it before the first start): `PF_VPN_BIND_IP=127.0.0.1 tests/net/local_only_capture.sh --require-linux`; record the PASS lines here. |
| L-07 | Model download through the temporary allowlist, and egress tests E6/E16 with the real model server (D1, G23 partial) | 11 | PENDING | Follow RB-07 section 4.1 with the chosen models; record the `PASS: the normal allowlist is active again` line and the E6/E16 `ollama` lines of `tests/net/egress_test.sh --require-linux` here. |
| L-05 | Argon2id password verification takes 250-500 ms on the target host (C4: m=64 MiB, t=3, p=4) | 6 | PENDING | DEV value (Apple silicon, backend container, 2026-12-22): 19 ms (best of 10), below the range; the C4 parameters are fixed and were not changed. On the production host, with the stack up, run `docker compose --profile core exec -T backend python -c "import timeit; from app.services.auth.passwords import Hasher; h = Hasher(); print(min(timeit.repeat(lambda: h._verify(h.dummy_hash, 'x'), number=1, repeat=10)))"` (seconds) and record the value here. Outside 0.25-0.5 s, the owner decides whether C4 gets other parameters. |
| L-08 | External digest on the real host (G38, D6) | 16 | PENDING | CI runs `tests/net/worm_test.sh` on Linux for real. On the production host, with the stack up, as root: `scripts/worm_digest.sh`, then `lsattr /var/lib/pf-worm/heads.log` (must show `a`), then `scripts/worm_digest.sh verify` (`external digest OK`). Record both here and add the schedule of `docs/operations.md` section 1. |
| M-01 | Contract test of the OpenAI adapter against the real API (V9, Phase 7 D6) | 7 | PENDING | Write the real key to `run/secrets/openai_api_key` (RB-01; group 10100, mode 0440), start the stack with `scripts/up.sh`, then run `scripts/contract_openai.sh --responses-model <id> --chat-model <id>` with models that do not reason. It makes 3 calls of at most 16 output tokens and never prints the key. Expected last line: `contract_openai: PASS (3 calls)`. Record date and output here. |
| M-02 | Platform overhead with the strict bounds (A1, B10 S2: first token p95 <= 150 ms warm, <= 800 ms cold, mock provider) | 7, 17 | PENDING | CI runs the same script with wide bounds (600 ms / 3000 ms) because shared runners are noisy. Since Phase 17 a turn is checked once and not again with every question: on the same busy computer p95 went from 443 to 618 ms down to 133 to 154 ms. DEV value (Apple silicon, 2026-12-22): p95 13.6 ms warm, 20.3 ms cold. On the target host, with the stack up: `PF_BENCH_STRICT=1 scripts/net.sh db`; record the `overhead_bench` line here. |
| M-03 | Recall@6 >= 0.8 on the owner's own documents (C9 quality gate) | 13 | PENDING | Outside of the repository, make a directory with `notes.jsonl` (`{"id": ..., "text": ...}` per line, one passage each) and `questions.jsonl` (`{"text": ..., "note": <id of the passage with the answer>}`), 40 questions or more. With the images built (`scripts/up.sh`), run `scripts/rag_eval.sh --owner DIR`. It has no network while it reads them and prints numbers only. Record date, number of questions and `recall_at_6` here. |
| M-04 | Escrow, dual control and break-glass drill with the real offline key (G11, G42) | 16 | PENDING | Do RB-10 section 2 once (paper, stick, offline key), then the drill of RB-10 section 7. Record date, the PASS line of `escrow.sh verify -`, and the states of the two operations here. Never record a secret. |
| M-05 | Load with the bounds of the release (G29, Phase 17 D3): 20 answers of 500 tokens at a time for 15 minutes, errors <= 0.1 %, overhead p95 <= 150 ms, memory < 1.5 GB, no growth | 17 | PENDING | CI runs two minutes with an overhead of 1500 ms (`net-load`): it finds gross faults only. DEV values (2026-12-26, two CPUs, computer busy with other work): no errors, 1060 MB, no growth, overhead p50 about 300 ms and p95 680 to 1080 ms, so **the bound of 150 ms was not reached there** (KG-055). On the target host before the first real start: `docs/OWNER_VERIFICATION.md` step 1.4. Record the line `load: ...: PASS`. |
| M-06 | Soak of 6 hours with the same bounds, memory, open files and tasks without growth (G29, Phase 17 D3) | 17 | PENDING | The nightly job `soak` runs 60 minutes. On the target host: `docs/OWNER_VERIFICATION.md` step 1.5. Record the line `load: ...: PASS`. |
| M-07 | Signing key of the owner, first signed release (G43, ADR-025) | 17 | PENDING | CI proves every refusal of `scripts/deploy.sh` with a key that exists for one run. Your own key: RB-03 sections 2 and 3. Record the line `VERIFIED: commit ...`. |
| V-A1 | Word error rate on the owner's recordings and real time factor <= 0.5 on the target hardware (Phase 14 D5) | 14 | PENDING | Outside of the repository, make a directory with 10 or more recordings of 10 seconds or longer: `fa-NAME.webm` (Persian) or `NAME.webm` (also .mp4, .m4a, .wav), each with the spoken words in `NAME.txt`. On the target host, with the images built (RB-13 section 1), run `scripts/voice_eval.sh --owner DIR`, then the same with `PF_STT_MODEL=large-v3-turbo` in front. It has no network and prints numbers only. Record `wer` and `rtf` of both here and choose the model. |
| V-A2 | Quality of Persian speech (Phase 14 D5, OD-5) | 14 | PENDING | Run `scripts/voice_eval.sh --listen DIR` with an empty directory outside of the repository, listen to the six files and fill in `rating.md`. Record the averages here. Below 3, or when it is not wanted, set `PF_PERSIAN_VOICE` to `device` or `off` (RB-13 section 4). |
