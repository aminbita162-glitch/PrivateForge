# RB-08: Disk full

Use this after the alert `DISK_FULL` (more than 85 % of the disk with the volumes is used) or when an
upload answers `INSUFFICIENT_STORAGE` (507).

## 1. What still works

A full volume refuses new files and nothing else: chats, search and old files go on, no row without
its file is stored, and jobs of the worker wait and repeat (CH-3, CH-4, CH-8). A full disk is worse:
PostgreSQL stops when it cannot write its WAL. Nothing is damaged by that, but the application
answers 503 until there is space again (CH-2). So act at the alert and not after it.

## 2. Find it

```
df -h
docker system df
docker system df -v | grep pf_
du -sh run .cache
```

| What grows | Why | Section |
| --- | --- | --- |
| Images and build cache | Every release leaves the old one behind | 3.1 |
| `pf_pg_backup` | WAL waits for a daily backup that fails | 3.2 |
| Logs of the containers | No limit in the engine | 3.3 |
| Directory of the backups | 14 daily, 8 weekly, 12 monthly snapshots | 3.4 |
| `pf_files_data` | Uploads and imported repositories | 3.5 |
| `pf_pg_data` | Messages, vectors, audit | 3.5 |
| `pf_ollama_models`, `.cache/models` | Models that are not used any more | 3.6 |
| `pf_prometheus_data`, `pf_loki_data` | 30 days, FULL profile | 3.6 |

## 3. Make space, the harmless things first

1. **Images.** `docker image prune` and `docker builder prune` remove only what no container and no
   tag uses. After that `scripts/up.sh` may have to build again. Never `docker volume prune` and never
   `docker system prune --volumes`: with a stopped stack they delete the database.
2. **WAL.** `scripts/backup/backup.sh` and read its output. A good backup empties the staging area. Do
   not delete WAL files by hand.
3. **Logs.** Set the limit of `docs/operations.md` section 2 and recreate the containers.
   `scripts/rotate_logs.sh` for the gateway.
4. **Backups.** Fewer snapshots are a protected operation (RB-10 section 5). Moving the directory to
   a larger disk is not: stop the schedule, copy it, change `PF_BACKUP_DIR`, run
   `scripts/backup/backup.sh`.
5. **Content.** Delete documents, projects or conversations in the application; the worker removes
   the bytes within ten minutes. `docker compose --profile maintenance run --rm pfctl retention run`
   deletes old rows. PostgreSQL uses the space again but does not give it back to the disk.
6. **Models and numbers.** `docker compose --profile full exec ollama ollama rm <name>` for models of
   no profile; `docker compose --profile full rm --stop prometheus loki` and then
   `docker volume rm pf_prometheus_data pf_loki_data` lose only the history of the numbers.

## 4. PostgreSQL does not start any more

1. `docker compose --profile core stop backend worker`.
2. Section 3 steps 1 and 3, until some GB are free. Never delete anything in `pf_pg_data`.
3. `docker compose --profile core up --detach --wait`. PostgreSQL repeats its WAL by itself.
4. If it still does not start: `docker compose logs postgres`, then RB-04.

## 5. Verify

1. `df -h` shows less than 85 %; the next `scripts/alerts.sh` does not name `DISK_FULL`.
2. `pfctl db-check` and `pfctl audit verify` report OK (`pfctl` as in RB-03).
3. Upload a small file and open it.
4. `scripts/backup/backup.sh` ends with `backup: done`.
