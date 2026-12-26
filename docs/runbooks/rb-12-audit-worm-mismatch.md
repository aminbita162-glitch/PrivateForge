# RB-12: Audit chain or external digest does not match

Use this after the alert `AUDIT_CHAIN_MISMATCH`, or when `pfctl audit verify` or
`scripts/worm_digest.sh verify` fails. The rows are evidence: do not repair anything first.

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. How it works

- `audit_log` and `egress_audit` are chains: every row carries the hash of the one before. A changed,
  inserted or missing row in the middle shows by itself (`pfctl audit verify`).
- Somebody with the rights of the schema owner could cut off the newest rows or write the whole chain
  again. For that, `scripts/worm_digest.sh` copies the newest hash of both chains to
  `/var/lib/pf-worm/heads.log` every day. On Linux the file is append-only (`chattr +a`).
- Rows after the last line of that file are not covered yet: at most one day.
- macOS has no such files; the script prints `SKIP-DEV` there.

## 2. First steps

1. `docker compose --profile core stop backend worker`. Leave postgres running.
2. Save the evidence to another disk: the output of the failed command, a copy of `heads.log`,
   `docker compose logs`, and the volume `pf_pg_data`. Do not run `pfctl retention run`; it refuses a
   broken chain anyway.
3. Run both checks and write down chain and row: `pfctl audit verify` and
   `scripts/worm_digest.sh verify`. For a copy of the file:
   `docker compose --profile maintenance run --rm -T pfctl audit verify --heads - < heads.log`.

## 3. What it means

| Output | Meaning |
| --- | --- |
| `FAILED` at a row, without `external digest` | A row was changed, inserted or removed in the middle |
| `row N was altered` | Row N has another hash than on the day it was recorded: the history was written again |
| `row N is missing` | Rows were removed at the end, or a young row went with a forged checkpoint |
| `line N is damaged`, `is not append-only any more` | The file itself was touched, which needs root |

Retention is not a mismatch: old rows go with a checkpoint, and the comparison knows both limits.

## 4. Harmless causes

- **A restore** (RB-04). Rows between the last WAL and the loss are gone. Compare the time of the
  missing row with the time of the restore. If it fits, start a new file and keep the old one:
  `chattr -a /var/lib/pf-worm/heads.log`, rename it to `heads-<date>.log`, `chattr +a` on the new
  name, then `scripts/worm_digest.sh`. Write down why.
- **An intentional change by hand** as `postgres`. There should be none; treat it as section 5.

## 5. Everything else is a compromise

Go to RB-02. The host account or the database superuser was used, so do not trust this host: rotate
the KEK (RB-05), the backup password (RB-10 section 6) and the provider key (RB-01), and restore a
snapshot from before the first wrong row on a clean host (RB-04). To find that time, compare
`heads.log` line by line with snapshots: `scripts/backup/restore.sh --snapshot <ID>` in a second
checkout on another host, then section 2 step 3 there.

## 6. Verify

Both checks report OK, and `scripts/worm_digest.sh` adds a line.
