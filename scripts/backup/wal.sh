#!/usr/bin/env bash
# Copies the newest WAL to the repository (Phase 16 D1), so that a restore loses at most the time
# since the last run (B10 S4: 15 minutes). A failure is the same alert as a failed backup.
# Usage: scripts/backup/wal.sh   (every 10 minutes; the CORE stack must be up; Linux: as root)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
backup_preflight

if [[ -d "$root/run/backup.lock" ]]; then
  echo "wal: the daily backup is running and takes the WAL with it"
  exit 0
fi
finish() {
  local rc=$?
  if [[ $rc -ne 0 ]]; then
    write_status backup "$(jq -cn --arg at "$(utc_now)" '{ok: false, at: $at}')"
    echo "FAIL: wal" >&2
  fi
}
trap finish EXIT
database wal
restic backup --quiet --host privateforge --tag wal /backup/postgres/wal
echo "wal: done"
