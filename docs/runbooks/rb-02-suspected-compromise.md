# RB-02: Suspected compromise

Use this when something happened that nobody of you did: an unknown session, an alert
`HONEYTOKEN_FAILED`, `POLICY_MISMATCH`, `OPERATION_WAITING`, `BREAK_GLASS` or `KEYS_CHANGED` without
a reason, a broken audit chain, a lost device, a key in the wrong place. Do section 1 first and think
afterwards: stopping costs nothing, data that has left cannot be brought back.

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. Stop (5 minutes)

1. Nothing goes outside any more: `docker compose --profile core stop egress-gateway`. Local models go on.
2. Nobody comes in any more: `docker compose --profile core stop caddy`.
3. Is it about the host itself, the KEK or the database? Then stop everything that holds a key:
   `docker compose --profile core stop backend worker`. Leave postgres running.
4. Revoke the provider key in the account of the provider (RB-01 section 1).
5. Do not delete, restart or repair anything else. In particular no `docker compose down --volumes`,
   no `pfctl retention run`, no reboot: the memory and the logs are evidence.

## 2. Save the evidence

To a disk that is not connected otherwise, before anything is changed:

1. `docker compose --profile core logs --no-color --timestamps > logs.txt`, `run/alerts.log`,
   `run/alerts/state.json`, and the log volume of the gateway (`pf_squid_logs`).
2. `pfctl audit verify > audit.txt 2>&1` and, on Linux, `scripts/worm_digest.sh verify` with a copy
   of `/var/lib/pf-worm/heads.log`.
3. `scripts/backup/backup.sh`. The snapshot is encrypted. Write down its id and that it is not a
   clean one.
4. Linux: `journalctl --since -7d`, `last`, `who`, the list of the VPN devices.

## 3. What happened

| Sign | Look at | Continue with |
| --- | --- | --- |
| Unknown session or login | Settings, "Sessions"; `LOGIN_FAILURES` | Section 4.1 |
| Lost or stolen device | The device had a session and the VPN | Section 4.1, remove the device from the VPN |
| `HONEYTOKEN_FAILED`, `POLICY_MISMATCH` | Page "Egress audit": time, profile, attestation | Section 4.2 |
| `RECONCILIATION_MISMATCH`, more tunnels than rows | `scripts/reconcile.sh`, `access.log` | Section 4.3 |
| Provider key seen by somebody, unknown costs | Usage in the account of the provider | RB-01 |
| `BREAK_GLASS`, `OPERATION_WAITING` that is not yours | `pfctl operations list` | Cancel it, then section 4.3 |
| Audit chain or external digest does not match | RB-12 | Section 4.3 |
| Escrow paper, stick or backup disk is gone | Which secrets were on it? | RB-10 section 6, RB-05 |

## 4. Act

### 4.1 Somebody has a session or the password

1. Start `caddy` again only for yourself: the published port is on the VPN address, so remove
   unknown devices there first.
2. Log in, revoke every other session, change the password. This ends all other sessions.
3. New second factor: RB-06.
4. `pfctl audit verify`; read the audit log from the first unknown login on.

### 4.2 Something left that should have stayed

1. The page "Egress audit" shows time, model, sensitivity and number of masked values. The
   content is in the conversation.
2. Whatever was in it counts as known: change those passwords, keys and tokens now.
3. Ask the provider to delete the data. `store=false` is not a deletion of what a provider keeps to
   detect abuse.
4. Leave the gateway stopped until the cause is known. A value that was not masked is a missing rule:
   add it to the watchlist (settings, "Privacy") and to a test, then start the gateway again.
5. After a honeytoken the circuit is open as well: RB-11.

### 4.3 The host or a container was used

Do not repair this host. Everything that was readable on it is known to somebody else.

1. Take the host off the network, but keep its disks.
2. Set up a clean host with a release that you trust: `scripts/deploy.sh` accepts only images and
   reports that were signed with the offline key (RB-03).
3. Restore the last snapshot from before the first sign (RB-04). `heads.log` gives the time (RB-12
   section 5).
4. New secrets, all of them: KEK (RB-05), backup password (RB-10 section 6), provider key (RB-01),
   proxy password (RB-07 section 3), password and second factor (section 4.1).
5. New escrow (RB-10 section 2). If the offline signing key was ever on that host, make a new pair
   (RB-03 section 2) and a new operations key (RB-10 section 2).

## 5. Verify, then open again

1. `pfctl audit verify`, `pfctl keys check` and `pfctl db-check` report OK.
2. `tests/net/egress_test.sh` (production: `--require-linux`), `tests/net/smoke_test.sh` and
   `scripts/check_hardening.sh`: every line is PASS.
3. `scripts/deploy.sh --verify-only` says `VERIFIED`.
4. Start `egress-gateway` last. Watch `scripts/alerts.sh` for a day.
5. Write down what happened, when it was seen, what may be known, and what was changed. If data of
   other people was involved, check whether you have to report it; the limit is often 72 hours.
