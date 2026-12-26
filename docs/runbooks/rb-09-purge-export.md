# RB-09: Purge and export

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. Delete one conversation or project

In the application, with a re-authentication. Its key is destroyed with it, so nothing is left to
read in the live database.

## 2. Export everything

The archive holds all conversations (JSON and Markdown), documents, files, projects and memory,
encrypted with `age` for one recipient. It is class C2.

1. On a device you trust, not on this host: `age-keygen -o identity.txt`. The line `# public key:`
   is the recipient. Whoever has `identity.txt` can read the archive.
2. Get an authorized operation `full_export` with that recipient (RB-10 section 3).
3. `docker compose --profile maintenance run --rm -T pfctl export --operation <ID> --recipient <age1...> > export.age`
   The last message is `pfctl export: <n> bytes`. An operation is good for one export.
4. Check it before you rely on it: section 3 step 2 with `--dry-run`.

`POST /api/v1/admin/export` gives the same archive to a session with the scope `export`.

## 3. Import

It adds what is missing and never changes a row that exists. The archive must be readable for the
container.

1. A new installation needs its owner first (`pfctl admin bootstrap`).
2. `docker compose --profile maintenance run --rm -T -v <directory>:/exchange:ro pfctl import --archive /exchange/export.age < identity.txt`
3. The result counts what was added. A line `is not accepted by this version` names a file that the
   validation refused.
4. `docker compose --profile core restart backend`, then its search knows the new texts. Files are
   checked again by the worker and can be opened after that.

## 4. Delete everything

Class C2. Account, settings, usage and the audit chains stay; they hold no content.

1. Export first if anything could be needed again.
2. Get an authorized operation `global_purge` (RB-10 section 3). With a signature the application
   carries it out at once; after break-glass run `pfctl operations execute --kind global_purge --id <ID>`.
3. Verify: no conversation, document or project is left; `pfctl audit verify` reports OK.

## 5. Purged content in the backups

A purge does not reach the snapshots. They keep the old content, encrypted, until the retention
removes them: up to 12 months. To end that earlier:

1. Run `scripts/backup/backup.sh` after the purge.
2. Change the policy to `keep_daily 1, keep_weekly 0, keep_monthly 0` (RB-10 section 5) and run
   `scripts/backup/backup.sh` again. Only the newest daily snapshot is left. The same happens in a
   second copy. Copies of the WAL go after 2 days.
3. Change the policy back with a second operation.
4. Exports are files outside of this system. Delete them yourself.
