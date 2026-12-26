# RB-05: KEK and DEK rotation

The KEK wraps all other keys. The DEKs encrypt the content. Rotate the KEK when somebody may have
seen the key file, the passphrase or an escrow copy; rotate a DEK after the alert `KEY_USES_HIGH`.

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

Every command has `--dry-run`, which changes nothing.

## 1. Before

1. `pfctl keys check` reports OK.
2. `scripts/backup/backup.sh` ends with `backup: done`.
3. Keep the present escrow. Every snapshot made until now needs the present KEK, and the oldest
   ones live for 12 months. Write the date of the rotation on it.

## 2. KEK with a key file (default)

1. `pfctl keys rotate-kek --dry-run` shows how many keys are wrapped again.
2. Get an authorized operation `kek_rotation` (RB-10 section 3).
3. `scripts/rotate_kek.sh --operation <ID>`. Backend and worker are stopped for some seconds.
4. The application now warns that the escrow is not confirmed. Write a new one (RB-10 section 2) and
   run `scripts/backup/backup.sh`.

## 3. KEK with a passphrase

Compose starts the stack with a key file. This applies only if the owner has chosen attended unlock
(OD-6). In the container that has `kek.meta`: `python -m app.cli.main keys rotate-kek --operation
<ID>`. It asks for the old passphrase and twice for the new one. Then restart the backend, run
`pfctl unlock`, and write the new passphrase on the escrow.

## 4. DEK

- All global columns: `pfctl keys rotate-dek --global`
- Audit attestations: `pfctl keys rotate-dek --audit`
- One conversation: `pfctl keys rotate-dek --conversation <ID>`

The new generation is used at once and old rows are encrypted again. No operation is needed: the KEK
and the escrow stay as they are. Then restart backend and worker, so that they load the new keys:
`docker compose --profile core restart backend worker`.

## 5. If a KEK rotation stops half way

All keys are wrapped again in one transaction, so they are either all old or all new.

1. `pfctl keys check`. OK: the old key file is still right; delete `run/secrets/kek_keyfile.next`.
2. `WrongKekError`: the new one is right. `mv run/secrets/kek_keyfile.next run/secrets/kek_keyfile`
   and check again.
3. Neither fits: stop, keep both files, and restore the snapshot of section 1 (RB-04).

## 6. Verify

`pfctl keys check`, `pfctl restore-check` and `pfctl audit verify` report OK, and
`scripts/backup/escrow.sh verify <new escrow>` says PASS.
