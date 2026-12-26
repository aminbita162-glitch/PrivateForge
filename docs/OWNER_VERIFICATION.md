# Owner verification

CI has checked everything a machine can check without your host, your keys and your data. This is the
rest. The release `v1.0.0` is your act, after every row here is PASS; until then the version is a
release candidate.

Record each result in `docs/verify.md`: the cell "Status" of the row becomes `PASS <date>` (or
`FAIL <date>`), and the line named here goes into the last cell. Never record a secret. Commit these
changes; `scripts/check_all.sh` counts what is left.

`pfctl` below stands for `docker compose --profile maintenance run --rm pfctl`. On Linux run the
scripts as root where `run/` belongs to root.

## 1. On the target host, before the first real start

These tests start and delete their own stack, so do them while no real data exists. Clone the
repository, install the container engine, `git`, `jq`, `openssl`, `curl` and `htpasswd`, then
`export PF_VPN_BIND_IP=127.0.0.1`.

| Step | Row | Command | Expected |
| --- | --- | --- | --- |
| 1.1 | L-06 | `scripts/frontend.sh install && scripts/frontend.sh build && tests/net/local_only_capture.sh --require-linux` | Every line `PASS`, among them the 20 scenarios with 0 packets and the positive control |
| 1.2 | - | `scripts/backend.sh install && scripts/net.sh up` | `PASS`, all services healthy. The next steps need this stack |
| 1.3 | M-02 | `PF_BENCH_STRICT=1 scripts/net.sh db` | A line `overhead_bench` with p95 of 150 ms or less (warm) and 800 ms or less (cold) |
| 1.4 | M-05 | `scripts/load.sh release` (15 minutes) | `load: answers=... errors=0.000% overhead ... p95=<=150 ms rss ...: PASS` |
| 1.5 | M-06 | `scripts/load.sh soak` (6 hours; `PF_SOAK_MINUTES` changes that) | The same line with `PASS` |
| 1.6 | - | `scripts/net.sh down` | The stack and its volumes are gone |

## 2. The host itself

| Step | Row | What to do | Expected |
| --- | --- | --- | --- |
| 2.1 | L-04 | `lsblk -f` and `sudo cryptsetup status <name>` for the disk with `/var/lib/docker` and for the disk with the backups | `crypto_LUKS` below both, `cipher: aes-xts-plain64` or better |
| 2.2 | L-03 | RB-07 section 2, start the stack (section 3), `sudo reboot`, then `sudo scripts/check_nft_persist.sh` and `tests/net/egress_test.sh --require-linux` | Every line `PASS`, no `SKIP` |
| 2.3 | L-05 | With the stack up, the command of row L-05 in `docs/verify.md` | A number between 0.25 and 0.5. Outside of that you decide whether the parameters change |
| 2.4 | L-08 | As root: `scripts/worm_digest.sh`, `lsattr /var/lib/pf-worm/heads.log`, `scripts/worm_digest.sh verify` | An `a` in the attributes; `external digest OK` |

`: > /var/lib/pf-worm/heads.log` must fail with `Operation not permitted`, also as root.

## 3. Keys and the first signed release

| Step | Row | What to do | Expected |
| --- | --- | --- | --- |
| 3.1 | M-07 | RB-03 section 2 on your own machine, commit `infra/signing/cosign.pub`, then RB-03 section 3 | `scripts/deploy.sh --verify-only` prints `VERIFIED: commit ...`; without the signature it prints `REFUSED` |
| 3.2 | M-04 | RB-10 section 2 (paper, stick, offline key), then the drill of RB-10 section 7 | `PASS` of `escrow.sh verify -`; one operation `EXECUTED` and one `CANCELLED` |
| 3.3 | V14 | On another machine with the backup disk: row V14 in `docs/verify.md` | `PASS: restore_drill` with 1800 seconds or less |

## 4. Models and the provider

| Step | Row | What to do | Expected |
| --- | --- | --- | --- |
| 4.1 | L-07 | RB-07 section 4.1 with the models you have chosen (OD-2) | `PASS: the normal allowlist is active again`; E6 and E16 for `ollama` are `PASS` |
| 4.2 | M-01, V9 | RB-01, then `scripts/contract_openai.sh --responses-model <id> --chat-model <id>` | `contract_openai: PASS (3 calls)` |

## 5. Your own data

Keep these files outside of the repository and delete the copies afterwards. No script here has a
network while it reads them, and none prints their content.

| Step | Row | What to do | Expected |
| --- | --- | --- | --- |
| 5.1 | V11 | 20 or more own screenshots, some with invented secrets: `scripts/ocr_owner_check.sh IN_DIR OUT_DIR`, then look at every picture in `OUT_DIR` | No secret can be read; bad pictures are blocked |
| 5.2 | V-A1 | 10 or more own recordings with their text: `scripts/voice_eval.sh --owner DIR` | `rtf` of 0.5 or less; you decide whether `wer` is good enough |
| 5.3 | V-A2 | `scripts/voice_eval.sh --listen DIR`, fill in `rating.md` | An average of 3 or more, or `PF_PERSIAN_VOICE` is `device` or `off` (OD-5) |
| 5.4 | V10 | Dictate and listen in each of your browsers, row V10 in `docs/verify.md` | It works; `audio scan: PASS` |
| 5.5 | M-03 | 40 or more own questions: `scripts/rag_eval.sh --owner DIR` | `recall_at_6` of 0.8 or more |

## 6. Decisions that are still open

| ID | Question | Until you decide |
| --- | --- | --- |
| OD-1 | Production host and VPN | Defaults for Tailscale (`PF_VPN_IFACE`) |
| OD-2 | Local models | No local profile is enabled |
| OD-3 | Embedding model: both are tied (ADR-030) | bge-m3 |
| OD-5 | Persian speech | Piper on the server |
| OD-6 | Attended or unattended unlock in production | Unattended, with a key file |
| OD-9 | Type of the second backup copy | A directory of the host |
| OD-11 | Splitting the escrow | By hand, RB-10 section 2 |
| W-001 | The waiver for Pillow ends on 2027-01-31 (`docs/WAIVERS.md`) | Then CI is red until it is renewed or a fix exists |
| - | Findings in the images that no update removes (KG-053; ffmpeg in OpenCV has Critical ones): `scripts/attest.sh report` | `scripts/deploy.sh` refuses until each has a waiver of yours (RB-03 section 6) |

Read `docs/threat-model.md`, section "Residual risks", too. With the release you accept them.

## 7. Release

1. `scripts/check_all.sh --collect` as in RB-03 section 3 step 5: no gate is `FAIL` or `PENDING`.
2. `VERSION` and `CHANGELOG.md`: `1.0.0` with the date. Commit, push, wait for a green main.
3. `git tag -a v1.0.0 -m "v1.0.0" && git push origin v1.0.0`
4. Deploy it with RB-03 section 3.
