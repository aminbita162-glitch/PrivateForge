# Operations

What has to run regularly beside the stack, and what it means. All commands run on the host in
the checkout, as a user who may use the container engine. `PF_VPN_BIND_IP` must be set.

## 1. Schedule

| When | Command | Purpose |
| --- | --- | --- |
| every 10 minutes | `scripts/alerts.sh` | Alerts for the owner (section 4) |
| daily 03:10 | `scripts/rotate_logs.sh` | New log file for the egress gateway, 30 are kept (section 2) |
| daily 03:20 | `docker compose --profile maintenance run --rm pfctl retention run` | Deletes old rows (section 3) |
| daily 02:30 | `scripts/backup/backup.sh` | Encrypted snapshot of database and files (section 6) |
| every 10 minutes | `scripts/backup/wal.sh` | The changes since then (section 6) |
| daily 04:00, Linux | `scripts/worm_digest.sh` | Newest hash of both audit chains, append-only (section 7) |
| weekly, Linux | `scripts/worm_digest.sh verify` | Compares the database with it (section 7) |
| weekly, by hand | the status of the workflow `Nightly`, `scripts/image_freshness.sh` | New flaws and moved digests; nobody is notified (section 8) |
| monthly, by hand | `scripts/restore_drill.sh --escrow <file>` | Proves that backups and escrow work (RB-04) |
| every 5 minutes, FULL profile only | `scripts/ship_logs.sh` | Brings the logs to Loki (section 5) |

cron (Linux), `crontab -e`:

```
PF_VPN_BIND_IP=<address>
*/10 * * * * cd <checkout> && scripts/alerts.sh >/dev/null
10 3 * * * cd <checkout> && scripts/rotate_logs.sh
20 3 * * * cd <checkout> && docker compose --profile maintenance run --rm pfctl retention run
30 2 * * * cd <checkout> && scripts/backup/backup.sh
*/10 * * * * cd <checkout> && scripts/backup/wal.sh >/dev/null
0 4 * * * cd <checkout> && scripts/worm_digest.sh
30 4 * * 0 cd <checkout> && scripts/worm_digest.sh verify
```

launchd (macOS): one file per line of the table in `~/Library/LaunchAgents`, loaded with
`launchctl bootstrap gui/$(id -u) <file>`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>privateforge.rotate-logs</string>
  <key>WorkingDirectory</key><string>CHECKOUT</string>
  <key>ProgramArguments</key><array><string>CHECKOUT/scripts/rotate_logs.sh</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>PF_VPN_BIND_IP</key><string>127.0.0.1</string>
    <key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><dict>
    <key>Hour</key><integer>3</integer><key>Minute</key><integer>10</integer>
  </dict>
</dict></plist>
```

For `scripts/alerts.sh` replace the last key by
`<key>StartInterval</key><integer>600</integer>`.

On a Linux host where `run/` belongs to root, use the crontab of root.

## 2. Logs

Every service writes to stdout; only the egress gateway has a log volume (`pf_squid_logs`). In the
FULL profile Loki keeps a copy of stdout (section 5).
Backend and worker write one JSON object per line: `ts`, `level`, `event`, `request_id`, `route`
(the template, not the path), `status`, `latency` in milliseconds, `tokens`, `sensitivity`,
`redaction_counts`. Bodies, headers, cookies, titles, addresses and file names are never written.
Records of libraries appear as `library.record` with their place in the code, without their text.

The engine keeps stdout for ever unless it is told otherwise. On the Linux host use journald and
its time limit, which gives the 30 days of the retention rules:

1. `/etc/docker/daemon.json`: add `"log-driver": "journald"`.
2. `/etc/systemd/journald.conf`: `MaxRetentionSec=30day`.
3. Restart both services and recreate the containers. `docker compose logs` works as before.

With the default driver a limit by size is possible instead:
`"log-driver": "json-file", "log-opts": {"max-size": "20m", "max-file": "10"}`.

## 3. Retention

`pfctl retention run` deletes as the owner of the schema; the application itself has no right to
delete audit rows. `--dry-run` only counts.

| Data | Kept | Deleted by |
| --- | --- | --- |
| `egress_audit` | 90 days | `pfctl retention run` |
| `audit_log` | 400 days | `pfctl retention run` |
| `usage_ledger` | 24 full months | `pfctl retention run` |
| Sessions | 7 days after their end | `pfctl retention run` |
| Parts of an answer (`message_chunks`) | 1 hour after its end | worker, every 10 minutes |
| Idempotency keys | 24 hours | worker, every 10 minutes |

Both audit chains are verified first. If one is broken, nothing is deleted, because the rows are
evidence. Before the oldest rows of a chain go, a row in `audit_checkpoints` keeps the hash at
which the verification starts from then on (DEV-9). A run that deleted something is an entry
`retention.applied` in the audit log.

With attended unlock there is no keyfile, so the command asks for the passphrase as soon as there
are egress rows to verify. Then run it by hand once a week, in the backend container that has the
salt: `docker compose --profile core exec backend python -m app.cli.main retention run`.

## 4. Alerts

There is no way out of the stack for mail or push services (DEV-2). An alert therefore appears

- as a banner in the application and in the list of the page "System" (owner and admin),
- as a line `RAISED ...` in `run/alerts.log`, and `CLEARED ...` when it is over,
- at a command of this host, when `PF_ALERT_CMD` in `.env` names one.

`PF_ALERT_CMD` is the absolute path of an executable, for example a script that shows a desktop
notification or writes to a pager. It is started once for each new alert, without a shell, with
exactly three arguments: code, severity (`warning` or `critical`) and a detail of numbers and
fixed words. It is ended after 30 seconds. A failure is a line `NOTIFY_FAILED` in the log.

When the result is older than 30 minutes, the application says that nobody has looked: the
scheduler of section 1 is missing or stopped.

| Code | Raised when | First step |
| --- | --- | --- |
| `EGRESS_DENIED` | 10 or more refused requests at the gateway within an hour | RB-07 section 5; what sent them? |
| `LOGIN_FAILURES` | 5 failed logins or re-authentications, or a lockout, within an hour | RB-06; `pfctl audit verify` |
| `POLICY_MISMATCH` | A send was refused by the second policy check | RB-02 |
| `PROVIDER_AUTH` | The provider rejected the key within the last hour | RB-01 |
| `BUDGET_80`, `BUDGET_100` | 80 % or 100 % of an hourly, daily or monthly cap | RB-11 |
| `DISK_FULL` | More than 85 % of the disk with the volumes is used | RB-08 |
| `BACKUP_FAILED` | The last backup failed or is older than 26 hours | Run `scripts/backup/backup.sh` and read its output (section 6) |
| `RESTORE_DRILL_FAILED` | The last drill failed or is older than 35 days | `reason` in `run/status/restore_drill.json`; RB-04 section 7 |
| `AUDIT_CHAIN_MISMATCH` | A chain does not verify; the backend checks every 10 minutes | RB-12 |
| `RECONCILIATION_MISMATCH` | Tunnels and audit rows differ | RB-07 section 5 |
| `HONEYTOKEN_FAILED` | A decoy was found in an outgoing request | RB-02, then RB-11 |
| `CIRCUIT_OPEN` | External sends are stopped | RB-11 |
| `KEY_USES_HIGH` | A key was used for 80 % of its limit | RB-05: `pfctl keys rotate-dek` |
| `OPERATION_WAITING` | A protected operation is requested or authorized | Not yours? Cancel it, then RB-02 |
| `BREAK_GLASS` | Break-glass was used on the host | RB-10 section 4; was it you? |
| `KEYS_CHANGED` | The keys were locked or unlocked since the last check, also by a restart | Was it you? |
| `SOURCE_UNAVAILABLE` | Something could not be measured, or the backend does not answer | The detail names it |

Counts cover one hour, so such an alert ends when it was quiet for that long. Backup and drill
raise no alert before their scripts have run for the first time.

## 5. Numbers and logs over time (FULL profile)

The backend answers `/metrics` on the internal network only; Caddy says 404. Prometheus asks it
every 15 seconds, Loki keeps the logs, and Grafana shows both on one dashboard. All three are
optional: the alerts of section 4 do not need them. To add them to a running CORE stack:

```
docker compose --profile full up --detach --wait --no-deps prometheus loki grafana
scripts/ship_logs.sh
```

`docker compose --profile full up --detach` starts them together with the local model server;
`--scale prometheus=0 --scale loki=0 --scale grafana=0` leaves them out.

- **Logs.** No container may read the socket of the engine, so `scripts/ship_logs.sh` on the host
  brings the lines since its last run (at most one day). Put it into the crontab of section 1:
  `*/5 * * * * cd <checkout> && scripts/ship_logs.sh >/dev/null`. The log of the egress gateway
  stays on its own volume.
- **Kept.** 30 days, numbers at most 2 GB, in the volumes `pf_prometheus_data` and `pf_loki_data`.
  Labels are fixed words, never content or ids.
- **Access.** Grafana has no published port and no login: whoever reaches it may look and change
  nothing. On a Linux host its address is reachable from the host only:
  `docker inspect --format '{{.NetworkSettings.Networks.pf_net_observe.IPAddress}}' pf-grafana-1`.
  From another device use a tunnel, `ssh -L 3000:<address>:3000 <host>`, then
  `http://localhost:3000`. Docker Desktop has no route to container addresses (KG-049).
- **No way out.** The networks are internal, and reports, update checks, news and plugin downloads
  are switched off (`tests/infra/test_observability_policy.py`, `tests/net/observe_test.sh`).

## 6. Backup

First setup, with the CORE stack up (Linux: as root):

1. Set `PF_BACKUP_DIR` in `.env`: an absolute path, best on another disk.
2. `scripts/backup/init.sh` makes the backup password, the restic repository and the policy, and
   switches WAL archiving on. It can be repeated; what exists stays.
3. Escrow, RB-10 section 2. Without it a lost disk is the loss of everything.
4. `scripts/backup/backup.sh`, then the schedule of section 1, then one restore drill.

- **Content.** One daily snapshot has a `pg_dump` (custom format), a base backup with verified
  checksums, the archived WAL, all encrypted files, the policy and, with attended unlock, `kek.meta`.
  `run/secrets` and the certificates are not in it (RB-04 section 1). Voice and embedding models are
  downloads, and the numbers and logs of the FULL profile are not saved.
- **Encryption.** restic encrypts with a password that has nothing to do with the KEK. Content is
  encrypted by the application as well, so both secrets are needed to read it.
- **Kept.** 14 daily, 8 weekly and 12 monthly snapshots; WAL copies 2 days. Another policy, or a
  second copy (`offsite`), is a protected operation (RB-10 section 5). Without a valid approval
  nothing is removed.
- **3-2-1.** The volumes, the repository on another disk, and the second copy on a disk that is
  somewhere else most of the time. Only this last one helps against fire, theft and ransomware.
- **No network, no cache.** The containers of restic have no network. restic runs with `--no-cache`,
  so nothing is left outside of the repository.
- **Never from the application.** Backend and worker have neither the password nor the repository.
- **Space.** WAL segments wait in the volume `pf_pg_backup` until the next daily backup. If that fails
  for days, the volume grows: see `DISK_FULL`.
- After a failed `scripts/backup/wal.sh` the alert `BACKUP_FAILED` stays until the next good
  `scripts/backup/backup.sh`.

## 7. External digest of the audit chains (Linux)

`scripts/worm_digest.sh` appends one line a day to `/var/lib/pf-worm/heads.log`, a file that not even
root can shorten without removing its attribute first. `scripts/worm_digest.sh verify` fails when a
recorded row was changed or is gone without retention (RB-12). It runs as root and needs a file
system with append-only files (ext4, XFS, Btrfs). Copy the file to another machine now and then:
root on this host could still replace it.

## 8. Scans, releases and long checks

- **Every push**: Semgrep, Bandit, gitleaks, pip-audit, npm audit, Trivy on lock files and images, Grype on
  the SBOMs, ZAP on the browser stack, short fuzzing, the chaos suite, load for two minutes. The job
  `release-gate` writes one report about all gates (artifact `check-all`).
- **Every night** (`.github/workflows/nightly.yml`): mutation scores, five minutes of new inputs for every
  parser, the whole OCR corpus, honeytokens, the real models, load for an hour, and the reports about
  licenses, newer releases, moved image digests and reproducible builds (artifact `reports`). A failure is
  shown in the list of runs and sent nowhere.
- **Before a release**: `scripts/load.sh release` and `scripts/load.sh soak` on the target host (M-05, M-06).
- **A moved digest** usually means security updates of the base image. Change `infra/IMAGES.lock` and every
  file that names it in one commit, and deploy it like any release (RB-03).
- **A release** starts only with `scripts/deploy.sh`. It needs the signature of the owner.
