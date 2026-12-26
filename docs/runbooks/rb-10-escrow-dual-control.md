# RB-10: Escrow, dual control and break-glass

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. What is protected

Operations of class C2 can destroy or carry away everything. Nobody can start them alone and at
once: request, 24 hours, signature of a key that is not on this host.

| Kind | Phrase | Carried out by |
| --- | --- | --- |
| `global_purge` | `PURGE EVERYTHING` | the application (RB-09) |
| `totp_disable` | `DISABLE TOTP` | the application |
| `kek_rotation` | `ROTATE THE KEK` | `scripts/rotate_kek.sh` (RB-05) |
| `full_export` | `EXPORT EVERYTHING` | `pfctl export` (RB-09) |
| `escrow_regeneration` | `REGENERATE THE ESCROW` | `scripts/backup/escrow.sh regenerate`, or `pfctl operations set-key` |
| `backup_policy` | `CHANGE THE BACKUP POLICY` | `scripts/backup/policy.sh` |

While one waits, the alert `OPERATION_WAITING` is shown. If it is not yours, cancel it and go to RB-02.

## 2. Escrow: first setup

Do this directly after `scripts/backup/init.sh`. Never photograph, mail or store the text in a cloud
or in this repository.

1. **Paper**: `scripts/backup/escrow.sh show`. Copy the lines by hand, with the check digits. With
   attended unlock write the KEK passphrase below.
2. **Stick**: `scripts/backup/escrow.sh usb <directory of the stick>`, then remove the stick.
3. **Check both**: `scripts/backup/escrow.sh verify <file>`, and `verify -` for the paper: type it
   and end with Ctrl-D. Both must say PASS.
4. Clear the terminal and its scrollback.
5. Put paper and stick into two different places away from this host.
6. Settings, "Escrow": confirm. The warning goes away. It returns by itself after a rotation of the
   KEK or a regeneration.

**Offline key**: on a device that is not this host, `minisign -G`. Keep the secret key there and a
copy of it with the paper. Bring only `minisign.pub` here:
`docker compose --profile maintenance run --rm -T pfctl operations set-key < minisign.pub`.
The first key needs the KEK; to replace one add `--operation <ID>` of an `escrow_regeneration`.

**Splitting the escrow** (optional, OD-11): no tool is installed for it. By hand, for the backup
password and the KEK: make two random texts of the same length with `openssl rand -hex 32`, and
combine all three digit by digit with XOR to a third text. All three parts are needed to get the
secret back, any two say nothing. This is 3-of-3, not 2-of-3: a lost part is a lost escrow, so make
two copies of each part. Test it with `verify` before you destroy the original.

## 3. An operation, the normal way

1. Page "System", "Protected operations": choose the kind, fill in its values, type the phrase,
   authenticate again. Write the values down: only their hash is stored.
2. Wait 24 hours. The operation is open for 7 more days, then it expires.
3. Copy the line that is shown into a file with a line feed at the end and bring it to the offline
   device. Compare kind and id with your request. `minisign -Sm <file>`.
4. Paste the content of the `.minisig` file, type the same values, "Execute".
5. The application carries out purge and TOTP disable at once. All others are now `AUTHORIZED`: run
   the command of section 1 with the id on the host. `pfctl operations list` shows ids and states.

## 4. Break-glass

For an emergency on the host in which a day is too long. It needs the KEK, writes
`break_glass.used` to the audit log and raises the alert `BREAK_GLASS`.

1. `pfctl operations break-glass --kind <kind> --confirm "<phrase>" --dry-run`, with
   `--params '<JSON>'` for `full_export` and `backup_policy`.
2. The same without `--dry-run`. The last line is the id.
3. Run the command of section 1; for purge and TOTP disable
   `pfctl operations execute --kind <kind> --id <ID>`.
4. Write down why. `pfctl audit verify` must report OK.

## 5. Policy and second copy of the backup

1. Request `backup_policy` with all four values. `offsite` is the absolute path of a directory of the
   host, for example of a disk that is connected for the backup; empty means none.
2. `scripts/backup/policy.sh set --operation <ID> --keep-daily 14 --keep-weekly 8 --keep-monthly 12 --offsite <directory>`
   with the same values.
3. `scripts/backup/backup.sh`. It compares the policy with the operation every time and removes
   nothing when they differ. `scripts/backup/policy.sh show` prints it.

## 6. New backup password

When an escrow copy is lost or was seen. If the copy also shows the KEK, do RB-05 as well.

1. Get an authorized `escrow_regeneration`.
2. `scripts/backup/escrow.sh regenerate --operation <ID>`: the old password opens nothing any more.
3. Section 2 again, steps 1 to 6.
4. A second copy keeps its old password. Delete the directory `privateforge` on that disk;
   `scripts/backup/backup.sh` makes it anew.
5. Whoever copied the repository before can still read that copy with the old password and KEK.

## 7. Drill, every six months

1. Fetch the paper and type it: `scripts/backup/escrow.sh verify -`.
2. `scripts/restore_drill.sh --escrow <file of the stick>` (RB-04 section 6).
3. Request `kek_rotation`, look at the alert, cancel it, and see `operation.cancelled` in the audit log.
4. Request a `backup_policy` with the present values and go all the way with the offline key.
5. `pfctl operations break-glass --kind kek_rotation --confirm "ROTATE THE KEK" --dry-run`
6. Record date and result in `docs/verify.md` (M-04).

## 8. If something fails

| Output | Meaning |
| --- | --- |
| `COOLDOWN_ACTIVE` | The 24 hours are not over |
| `OPERATION_STATE` | It was used, cancelled or has expired. Each one works once |
| `SIGNATURE_INVALID` | Another key, another line, or the line feed at the end is missing |
| `PARAMS_MISMATCH` | The values are not the requested ones |
| `OPERATION_OPEN` | One operation of a kind at a time; cancel the other one |
| `nobody approved this policy` | `run/backup/policy.json` was changed by hand. Who did it? RB-02 |
