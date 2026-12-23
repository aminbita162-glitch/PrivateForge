# RB-07: Egress maintenance

Status: skeleton (Phase 3). Completed in later phases (Phase 10 adds the temporary
allowlist workflow and the reconciliation job; Phase 16/17 finish operations).

Scope: the only outbound path, backend -> egress-gateway (Squid, CONNECT-only,
basic auth, `dstdomain api.openai.com`) -> internet, and Squid's resolver
(Unbound, DNS over TLS to Quad9) on `net_egress_out`, plus the host nftables
ruleset `infra/nft/pf.nft` (C1.3) on the Linux host.

## 1. Start and verify (DEV and PROD)

1. `export PF_VPN_BIND_IP=<address>` (DEV `127.0.0.1`; PROD: the VPN address, OD-1).
2. `scripts/frontend.sh install && scripts/frontend.sh build`
3. `scripts/up.sh` (preflight -> secrets -> certificates -> `docker compose up --wait`).
   On Linux, secret files get group 10100 / mode 0440, which needs root:
   `sudo scripts/render_secrets.sh` and `sudo scripts/gen_certs.sh` first.
4. `tests/net/egress_test.sh` (PROD: `--require-linux`), `tests/net/smoke_test.sh`,
   `scripts/check_hardening.sh`. Every line must be PASS.

## 2. Host firewall (Linux host only)

1. Render: `PF_VPN_IFACE=<tailscale0|wg0> scripts/render_nft.sh` -> `run/nft/pf.nft`.
2. Check and load: `sudo nft -c -f run/nft/pf.nft && sudo nft -f run/nft/pf.nft`.
3. Persist: copy the rendered file to `/etc/nftables.d/pf.nft`, add
   `include "/etc/nftables.d/pf.nft"` to `/etc/nftables.conf`, enable
   `nftables.service` and order it after Docker
   (`systemctl edit nftables.service` -> `[Unit] After=docker.service`).
4. Reboot, start the stack, then run `sudo scripts/check_nft_persist.sh` [L] and
   record the result in `docs/verify.md` (row L-03).

## 3. Rotate the proxy password

TODO (Phase 10/16): stop backend and egress-gateway, move the old
`run/secrets/egress_proxy_*` files aside, re-render (render_secrets.sh refuses to
overwrite), restart, run `tests/net/egress_test.sh`.

## 4. Change the allowlist

The allowlist is exactly `api.openai.com` (C1.1) and the Unbound transparent zone
(C1.2). Any change is a directive change (owner decision); the temporary allowlist
workflow is added in Phase 10.

## 5. Logs and reconciliation

- Squid: volume `pf_squid_logs` (`access.log`, `cache.log`); logformat `pf` records
  time, client, user, method, CONNECT target, status, bytes; never headers.
- Unbound: `docker compose logs unbound` (query names only).
- Reconciliation (E15, DEV-13): `scripts/reconcile.sh` compares the CONNECT tunnels of the
  backend with the ALLOWED rows of `egress_audit` (one row and one tunnel per attempt).
  Run it hourly from the host scheduler, for example
  `7 * * * * cd <checkout> && scripts/reconcile.sh` in cron.
- Exit 1 prints an `ALERT` line. More tunnels than rows: something used the proxy without the
  privacy gateway; stop the backend, keep both logs, then `pfctl audit verify`. More rows than
  tunnels: sends that never reached the proxy (check `cache.log` and the provider errors).
- Rotate `access.log` only together with the retention of `egress_audit`: both sides are
  counted from their beginning.

## 6. Failure handling

TODO: proxy unhealthy, DoT upstream unreachable, nft table missing after reboot.
Fail-closed: without the proxy the backend has no route to the internet.
