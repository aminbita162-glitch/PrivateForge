# RB-03: Deploy and rollback

A release is a commit or tag of this repository. Images are built on the host from pinned bases;
nothing is pulled at run time. On Linux run the scripts as root where `run/` belongs to root.

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. Before

1. CI of the commit is green.
2. `scripts/backup/backup.sh` ends with `backup: done`. This snapshot is the way back.
3. Write down the running commit: `git rev-parse HEAD`.
4. Does the release change the schema?
   `git diff --stat HEAD <new> -- backend/alembic/versions`. Any line means yes.

## 2. Deploy

1. `git fetch --tags && git switch --detach <new>`
2. `scripts/frontend.sh install && scripts/frontend.sh build`
3. `docker compose --profile core build`
4. Only with a schema change: `docker compose --profile core stop backend worker`, then
   `pfctl migrate`.
5. `scripts/up.sh`

## 3. Verify

1. `pfctl db-check` and `pfctl audit verify` report OK.
2. `scripts/check_hardening.sh` and `tests/net/egress_test.sh`: every line is PASS.
3. Log in, open an old conversation, send one message to a local model.
4. The page "System" shows no new alert after the next run of `scripts/alerts.sh`.

## 4. Roll back

- **Without a schema change**: `git switch --detach <old>`, then section 2 steps 2, 3 and 5.
- **With a schema change**: the old version does not know the new schema, and there is no
  downgrade. Go back to the snapshot of section 1: `git switch --detach <old>`, then RB-04
  section 3 with `--snapshot ID`. Everything written after that snapshot is lost, so make a
  `pfctl export` first when the new version still runs (RB-09).

## 5. If something fails

| What | Meaning | Action |
| --- | --- | --- |
| A build fails three times | A pinned download is not reachable or has another content | Nothing changed; the old containers still run. Try later |
| `pfctl migrate` fails | Every migration is one transaction | The old schema is still there: roll back without a schema change |
| The backend is not healthy | `docker compose logs backend` names the setting | Fix it, or roll back |
