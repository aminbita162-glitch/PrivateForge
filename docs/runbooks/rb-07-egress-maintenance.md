# RB-07: Egress maintenance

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

The password lets the backend, and nobody else, use the gateway. Rotate it once a year and after
RB-02. Both files belong together: the backend reads `egress_proxy_auth`, Squid reads the bcrypt
line in `egress_proxy_passwd`. On Linux as root:

```
umask 077
new="$(openssl rand -hex 32)"
printf 'backend:%s' "$new" > run/secrets/egress_proxy_auth.next
printf '%s' "$new" | htpasswd -niB -C 10 backend | tr -d '\r' | sed '/^$/d' > run/secrets/egress_proxy_passwd.next
unset new
for f in egress_proxy_auth egress_proxy_passwd; do
  chgrp 10100 "run/secrets/$f.next"; chmod 0440 "run/secrets/$f.next"
  mv "run/secrets/$f.next" "run/secrets/$f"
done
docker compose --profile core up --detach --wait --force-recreate --no-deps egress-gateway backend
```

On Docker Desktop leave out `chgrp`. A sops file needs the new `egress_proxy_password` as well. Then
run `tests/net/egress_test.sh`: E3 proves the new password, E12 that a wrong one is refused.

## 4. Change the allowlist

The allowlist is exactly `api.openai.com` (C1.1) and the Unbound transparent zone
(C1.2). Any permanent change is a directive change (owner decision). The only temporary
change is the download of local models (FULL profile), and only this script makes it.

### 4.1 Fetch local models (temporary allowlist)

1. Choose the models (owner decision). `scripts/bench_local.py` compares candidates.
2. `export PF_VPN_BIND_IP=<address>`, then `scripts/fetch_models.sh --local-model <name> [<name> ...]`.
   The script stops the backend, restarts the egress gateway and Unbound with an allowlist
   that holds only the model registry (`registry.ollama.ai` and its download storage), pulls
   the models into the volume `pf_ollama_models` and restores the normal files.
3. The last lines must say `PASS: the normal allowlist is active again`. After a `FAIL` the
   egress gateway stays stopped: nothing can leave. Fix the cause, then start it with
   `docker compose --profile full up --detach --wait --force-recreate unbound egress-gateway`.
4. Run `tests/net/egress_test.sh` (PROD: `--require-linux`); every line must be PASS.
5. Start the model server: `docker compose --profile full up --detach --wait`.
6. Configure and enable the profile, then probe it:
   `pfctl models set --profile Local --model-id <name> --context-window <n> --max-output-tokens <n>`,
   `pfctl models enable --profile Local`, `pfctl models check`. The context window must not be
   larger than the one the server uses for this model; the server cuts longer input silently.

The registry redirects downloads to one storage host. If a pull is refused with 403 in
`access.log` for another host, stop: a new host is an owner decision.

### 4.2 Offline alternative (sideload)

No allowlist change. On a trusted machine with internet, pull the models with the image of
`infra/ollama/Dockerfile`, then copy the content of its model directory:

1. There: `tar -C <model directory> -cf models.tar blobs manifests`, `sha256sum models.tar`.
2. Carry the file to the host and compare the SHA-256.
3. Here: `docker compose --profile full stop ollama`, then
   `docker run --rm -i --network none --user 10003:10003 --entrypoint tar -v pf_ollama_models:/models pf-ollama:local -C /models -xf - < models.tar`.
4. Continue with 4.1 step 5.

### 4.3 Compare candidate models

`docker compose --profile full exec -T backend python - --model <name> --model <name> < scripts/bench_local.py`
prints latency, tokens per second and quality notes. It ranks nothing: the owner chooses.

## 5. Logs and reconciliation

- Squid: volume `pf_squid_logs` (`access.log`, `cache.log`); logformat `pf` records
  time, client, user, method, CONNECT target, status, bytes; never headers.
- Unbound: `docker compose logs unbound` (query names only).
- Reconciliation (E15, DEV-13): `scripts/reconcile.sh` compares the CONNECT tunnels of the
  backend with the ALLOWED rows of `egress_audit` (one row and one tunnel per attempt).
  `scripts/alerts.sh` runs it (docs/operations.md). Squid logs a tunnel when it closes, so sends
  of the last minutes are left for the next run until 15 minutes pass without a new one; the
  comparison goes back 28 days.
- Exit 1 prints an `ALERT` line. More tunnels than rows: something used the proxy without the
  privacy gateway; stop the backend, keep both logs, then `pfctl audit verify`. More rows than
  tunnels: sends that never reached the proxy (check `cache.log` and the provider errors).
- Rotation: `scripts/rotate_logs.sh` once a day. It keeps 30 parts, and the reconciliation reads
  all of them. Do not delete or rotate the files in another way: a missing part looks like sends
  that never reached the proxy.

## 6. Failure handling

Without the gateway the backend has no route to the internet, so every failure here means that
nothing is sent. External profiles answer with an error, local ones go on (CH-7). Never solve such a
failure with another network, a published port or a direct route for the backend.

| What | How to see it | Action |
| --- | --- | --- |
| The gateway is not healthy | `docker compose logs egress-gateway`, `cache.log` | A line about the password file: section 3. Otherwise `docker compose --profile core up --detach --wait --force-recreate egress-gateway` |
| `407` in `access.log` | The two password files do not belong together | Section 3 |
| `403` in `access.log` | A host that is not on the allowlist | What asked for it? Not the application: RB-02 |
| No name can be resolved, `503` for `api.openai.com` | `docker compose logs unbound`: timeouts to port 853 | The network of the host blocks DNS over TLS. Try `openssl s_client -connect 9.9.9.9:853` on the host; there is no fallback to plain DNS |
| The page "System" says that the check `proxy_path` failed | The handshake with the provider through the gateway failed | The two rows above; the check is repeated by itself |
| `check_nft_persist.sh` fails after a reboot | The table `inet pf` is missing or older than the bridges | Stop caddy, section 2 steps 1 to 3, start caddy. Without the table the containers are still separated, but nothing guards the host itself |
| The clock of the host is wrong | Certificates are refused, codes are refused (CH-9) | `timedatectl set-ntp true`, then recreate the backend |

After every repair: `tests/net/egress_test.sh` (production: `--require-linux`), every line PASS.
