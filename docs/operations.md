# Operations

What has to run regularly beside the stack, and what it means. All commands run on the host in
the checkout, as a user who may use the container engine. `PF_VPN_BIND_IP` must be set.

## 1. Schedule

| When | Command | Purpose |
| --- | --- | --- |
| daily 03:10 | `scripts/rotate_logs.sh` | New log file for the egress gateway, 30 are kept (section 2) |
| daily 03:20 | `docker compose --profile maintenance run --rm pfctl retention run` | Deletes old rows (section 3) |

cron (Linux), `crontab -e`:

```
PF_VPN_BIND_IP=<address>
10 3 * * * cd <checkout> && scripts/rotate_logs.sh
20 3 * * * cd <checkout> && docker compose --profile maintenance run --rm pfctl retention run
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

## 2. Logs

Every service writes to stdout; only the egress gateway has a log volume (`pf_squid_logs`).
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
