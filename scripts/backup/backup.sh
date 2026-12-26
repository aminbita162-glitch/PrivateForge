#!/usr/bin/env bash
# Daily backup (Phase 16 D1): dump and verified base backup of the database, all files and the
# archived WAL go into one snapshot of the encrypted repository; then old snapshots are removed
# (14 daily, 8 weekly, 12 monthly), the repository is checked and the second copy is made.
# A retention other than the default counts only when dual control approved exactly these numbers
# (scripts/backup/policy.sh); otherwise nothing is removed.
# Result: run/status/backup.json. A failed or missing backup is an alert (docs/operations.md).
# Usage: scripts/backup/backup.sh   (once a day; the CORE stack must be up; Linux: as root)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
backup_preflight

lock="$root/run/backup.lock"
if ! mkdir "$lock" 2>/dev/null; then
  echo "FAIL: backup: another backup is running (or remove $lock)" >&2
  exit 1
fi
finish() {
  local rc=$?
  rmdir "$lock"
  if [[ $rc -ne 0 ]]; then
    write_status backup "$(jq -cn --arg at "$(utc_now)" '{ok: false, at: $at}')"
    echo "FAIL: backup" >&2
  fi
}
trap finish EXIT

# approved: the policy is the default, or an executed operation has exactly these numbers.
approved() {
  local answer params
  params="$(jq -c '{keep_daily, keep_weekly, keep_monthly, offsite}' "$pf_policy")"
  if [[ "$params" == '{"keep_daily":14,"keep_weekly":8,"keep_monthly":12,"offsite":""}' ]]; then
    return 0
  fi
  if answer="$(pfctl operations check --kind backup_policy --params "$params" \
    --id "$(jq -r '.operation // "00000000-0000-0000-0000-000000000000"' "$pf_policy")" 2>/dev/null)"; then
    return 0
  fi
  if [[ "$answer" == *"no such approved operation"* ]]; then
    echo "FAIL: backup: nobody approved this policy (RB-10); nothing is removed" >&2
    return 1
  fi
  # Attended unlock: the check needs the passphrase, and a scheduled job has none.
  echo "backup: the policy cannot be verified now; nothing is removed" >&2
  return 2
}

# No secrets: the policy, and with attended unlock the salt that belongs to the passphrase.
for note in "$pf_policy" "$root/run/kek.meta"; do
  if [[ -e "$note" ]]; then keep_note "$note"; fi
done
database base
restic backup --quiet --host privateforge --tag daily /backup
database prune

rc=0
approved || rc=$?
if [[ $rc -eq 0 ]]; then
  restic forget --quiet --tag daily --group-by tags --prune \
    --keep-daily "$(jq -er .keep_daily "$pf_policy")" \
    --keep-weekly "$(jq -er .keep_weekly "$pf_policy")" \
    --keep-monthly "$(jq -er .keep_monthly "$pf_policy")"
  # The WAL between two daily backups is inside of the later one as well.
  restic forget --quiet --tag wal --group-by tags --keep-within 2d --prune
elif [[ $rc -eq 1 ]]; then
  exit 1
fi
restic check --quiet
if [[ $rc -eq 0 && -n "$(jq -r .offsite "$pf_policy")" ]]; then
  scripts/backup/offsite.sh
fi
write_status backup "$(jq -cn --arg at "$(utc_now)" '{ok: true, at: $at}')"
echo "backup: done, $(restic snapshots --json --tag daily | jq length) daily snapshots"
