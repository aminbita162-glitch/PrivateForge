#!/usr/bin/env bash
# Second copy of the repository in another place (3-2-1, Phase 16 D1): encrypted snapshots are
# copied to the directory that the approved policy names, for example a disk that is taken away
# afterwards, or a network share that the host has mounted. The container has no network. Other
# targets wait for a decision of the owner (OD-9) and are refused.
# backup.sh calls this after every backup when the policy has a target.
# Usage: scripts/backup/offsite.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
backup_preflight

target="$(jq -r '.offsite // ""' "$pf_policy")"
if [[ -z "$target" ]]; then
  echo "FAIL: offsite: the policy has no target (scripts/backup/policy.sh)" >&2
  exit 1
fi
if [[ "$target" != /* ]]; then
  echo "FAIL: offsite: only a directory of this host is supported (OD-9)" >&2
  exit 1
fi
if [[ ! -d "$target" ]]; then
  echo "FAIL: offsite: $target is not there (disk not connected?)" >&2
  exit 1
fi
if [[ "$(df -P "$target" | awk 'NR == 2 { print $6 }')" == "$(df -P "$PF_BACKUP_DIR" | awk 'NR == 2 { print $6 }')" ]]; then
  echo "WARNING: offsite: $target is on the same file system as the repository" >&2
fi
copy="$target/privateforge"
mkdir -p "$copy"
if [[ "$(uname -s)" == Linux ]] && ! chown "$pf_backup_uid:$pf_backup_gid" "$copy" 2>/dev/null; then
  echo "WARNING: offsite: the owner of $copy cannot be set; it must be writable for $pf_backup_uid" >&2
fi
second() {
  pf_compose run --rm -T --no-deps -v "$copy:/offsite" \
    -e RESTIC_REPOSITORY=/offsite -e RESTIC_FROM_PASSWORD_FILE=/run/secrets/restic_password \
    backup --no-cache "$@" </dev/null
}
if [[ ! -e "$copy/config" ]]; then
  second init --from-repo /repo --copy-chunker-params >/dev/null
fi
second copy --quiet --from-repo /repo
second forget --quiet --tag daily --group-by tags --prune \
  --keep-daily "$(jq -er .keep_daily "$pf_policy")" \
  --keep-weekly "$(jq -er .keep_weekly "$pf_policy")" \
  --keep-monthly "$(jq -er .keep_monthly "$pf_policy")"
second forget --quiet --tag wal --group-by tags --keep-within 2d --prune
second check --quiet
echo "offsite: done, $(second snapshots --json --tag daily | jq length) daily snapshots in $copy"
