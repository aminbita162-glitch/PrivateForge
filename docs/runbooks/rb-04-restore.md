# RB-04: Restore

Use this after the loss of a disk or host, or when the data is damaged. Goal: running again within
30 minutes, with at most 15 minutes lost if `scripts/backup/wal.sh` runs every 10 minutes (B10 S4).

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. What you need

- the repository of this project at the commit that ran before (RB-03),
- the disk or directory with the backups (`PF_BACKUP_DIR`, or the second copy: the directory
  `privateforge` on the offsite disk),
- the escrow text, on paper or on the stick (RB-10). Without it nobody can read the backups.
  A snapshot from before a rotation needs the escrow of that time.

`run/secrets` and `run/certs` are not in the backup. They are made anew: passwords inside of the
stack and the pepper are random values that nothing in the database depends on. The key of the
model provider is written again by hand (RB-01). Browsers must trust the new CA.

## 2. New host

1. Install the container engine, `git`, `jq`, `openssl` and `htpasswd`; on Linux also RB-07 section 2.
   Encrypt the disk.
2. Clone, check out the commit, create `.env` from `.env.example` with `PF_VPN_BIND_IP` and
   `PF_BACKUP_DIR`.
3. `scripts/frontend.sh install && scripts/frontend.sh build`
4. `scripts/render_secrets.sh && scripts/gen_certs.sh`
5. `rm -f run/secrets/kek_keyfile`, then `scripts/backup/escrow.sh write <escrow file> run/secrets`.
   To type it from paper use `-` instead of the file and end with Ctrl-D. `typing error` means that
   the check digits do not fit; nothing was written.
6. `docker compose --profile core build`
7. Go on with section 3 step 3.

## 3. Same host

A restore never writes over data. The old volumes must go, so keep a copy as long as you are not
sure.

1. `docker compose --profile core --profile full --profile voice down`
2. Copy the volumes `pf_pg_data`, `pf_pg_backup` and `pf_files_data` to another disk if they could
   still be needed (also as evidence, RB-02), then `docker volume rm` these three.
3. `scripts/backup/restore.sh`, or `scripts/backup/restore.sh --snapshot <ID>` for an older state.
   The snapshots: `docker compose -f docker-compose.yml -f docker-compose.backup.yml --profile
   maintenance run --rm --no-deps backup --no-cache snapshots`.
4. The last line must be `restore: done`. The database now has the newest WAL of the repository.
5. Policy of the backup: `mkdir -p run/backup`, then
   `docker compose --profile core exec -T postgres cat /var/lib/postgresql/backup/notes/policy.json > run/backup/policy.json`
   and `scripts/backup/init.sh`.
6. `scripts/up.sh`

## 4. Unlock with a passphrase

The escrow says `kek: none` and the passphrase is written below it by hand. The salt that belongs to
it is in the same directory as the policy, as `kek.meta`. Put it where `PF_KEK_META_FILE` points,
then `pfctl keys check` asks for the passphrase and must say OK.

## 5. Verify

1. `pfctl db-check`, `pfctl keys check`, `pfctl audit verify`: OK.
2. `pfctl restore-check` decrypts 10 random conversations and files and builds the index.
3. Log in with password and second factor, open a conversation and a document.
4. `scripts/backup/backup.sh` ends with `backup: done`.
5. Linux: `scripts/worm_digest.sh verify`. After a loss of the last minutes a missing row is
   expected; RB-12 section 4 says how to go on.
6. Write the audit gap down: from the time of the last WAL to now nothing is recorded.

## 6. Drill, once a month

`scripts/restore_drill.sh --escrow <file>` does all of this in a compose project of its own beside
the running stack and removes it again. The last line is `PASS: restore_drill` with the seconds.
`RESTORE_DRILL_FAILED` is raised when it failed or is older than 35 days. Once a year do it on other
hardware (`docs/verify.md` V14).

## 7. If something fails

| Output | Meaning | Action |
| --- | --- | --- |
| `does not open the repository` | Wrong backup password | An older escrow? After `escrow.sh regenerate` only the new one fits; a second copy keeps the old one |
| `WrongKekError` | The KEK belongs to another time | The escrow from before or after the rotation (RB-05) |
| `the volume ... exists` | The installation is not empty | Section 3 step 2 |
| `the base backup is damaged` | Checksums differ | `--snapshot` with an older one, then the second copy |
| `is no repository` | `PF_BACKUP_DIR` is wrong or the disk is missing | Connect it; an absolute path is needed |
