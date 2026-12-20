# Verify-at-build items and host-class gates

Gate classes (PART B4): [D] automated in DEV/CI; [L] needs a real Linux host,
run by the owner from the provided scripts; [M] manual owner verification.
[L] and [M] items stay PENDING here, with exact owner instructions, until run.

| ID | Item | Closing phase | Status | Result / evidence |
| --- | --- | --- | --- | --- |
| V1 | Not defined in the directive (KG-005) | 3 | RECORDED | No definition exists in PART A-E; Phase 3 verification results are listed below. |
| V2 | nftables bridge/interface names match the ruleset (C1.3) | 3 | PASS [D]; L re-check PENDING | CI job `net`: bridges br-pf-pub/web/data/llm/egin/out exist; E11/E13/E17 drop counters of `inet pf` increase, so the `br-pf-*` iifname matches work. PROD host: `sudo scripts/check_nft_persist.sh` (row L-03). |
| V3 | Squid build accepts the generated password hash format (C1.1) | 3 | PASS | Squid 6.13 (Debian 6.13-2+deb13u4) `basic_ncsa_auth` accepts the htpasswd bcrypt line (`$2y$`, cost 10) from render_secrets.sh: E3 tunnel established, E12 wrong/no credentials => 407. No format change needed. |
| V4 | Not defined in the directive (KG-005) | 3 | RECORDED | See V1. |
| V5 | Unbound resolves api.openai.com incl. CNAME chains under the refuse zone (C1.2) | 3 | PASS | Unbound 1.26.3, refuse zone kept: query from 172.31.0.2 for api.openai.com => NOERROR, 2 A records, no CNAME in the answer at verification time (2026-12-20, DEV and CI); example.com => REFUSED; non-allowed client => REFUSED; ADD-24 log check PASS. C1.2 fallback NOT applied, no ADR-003 addendum. A future CNAME is resolved inside Unbound (transparent zone), the client query name stays api.openai.com. |
| V6 | Not defined in the directive (KG-005) | 3 | RECORDED | See V1. |
| V7 | Not defined in the directive (KG-005) | 3 | RECORDED | See V1. |
| V8 | Not defined in the directive sections read so far (KG-002) | - | PENDING | |
| V9 | SDK stream event mapping verified by fixtures against the installed SDK (C12) | 7 | PENDING | |
| V10 | Manual owner verification [M] (Phase 14 text) | 14 | PENDING | |
| V11 | Owner screenshots [M] (Phase 12 text) | 12 | PENDING | |
| V12 | Not defined in the directive sections read so far (KG-002) | - | PENDING | |
| V13 | Defined in Phase 13 text (not yet in Phase 5) | 13 | PENDING | |
| V14 | Defined in Phase 16 text | 16 | PENDING | |

## Phase 3 verification notes (red-risk items of the phase text)

| Item | Result |
| --- | --- |
| Unbound port 53 as non-root | `sysctls: net.ipv4.ip_unprivileged_port_start: 0` accepted by Docker 29.5 (Desktop, arm64) and by the CI runner's Docker; unbound runs as 101:102 with cap_drop ALL (DEV-14). |
| Read-only containers, writable paths | tmpfs: caddy `/config` `/data` (uid 1000), squid `/var/run/squid` `/var/spool/squid` (uid 13), unbound `/run` (uid 101), worker `/run/pf-worker` (uid 10002), postgres `/run/pf-tls` `/var/run/postgresql` (uid 999); `/tmp` everywhere. Squid needs uid-owned tmpfs (pid file). |
| Squid password file hash format | V3. |
| Network at build time only | apt (Debian archive) and pip (PyPI wheels, `--require-hashes`) run during image builds; runtime containers have no route except egress-gateway/unbound via net_egress_out (E1-E17). |
| nft scope | Every drop rule matches `br-pf-*` (or `ct status dnat` + dport 8443); the runner keeps its connectivity (later CI steps and artifact upload succeed). |
| Docker embedded DNS on internal networks | Containers attached only to internal networks get no external resolution (E7, E16). |

## Host-class gates ([L] / [M])

| ID | Gate | Phase | Status | Owner instructions |
| --- | --- | --- | --- | --- |
| L-03 | nftables ruleset persists across reboot and loads after Docker (C1.3 note 4, G07 L re-run) | 3 | PENDING | On the Linux host: follow RB-07 section 2, reboot, start the stack, run `sudo scripts/check_nft_persist.sh` (all PASS) and `tests/net/egress_test.sh --require-linux`; record the output here. |
