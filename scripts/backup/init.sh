#!/usr/bin/env bash
# First step of the backup (Phase 16 D1): password, repository, policy, WAL archiving. Repeating it
# changes nothing that exists. Afterwards: scripts/backup/escrow.sh, then scripts/backup/backup.sh.
# The password is random and has nothing to do with the KEK (ADR-013). It is never printed here.
# Usage: scripts/backup/init.sh   (the CORE stack must be up; Linux: as root)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/secret_files.sh
source "$root/scripts/lib/secret_files.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
backup_preflight
pf_secret_preflight

password="$root/run/secrets/restic_password"
if [[ ! -e "$password" ]]; then
  if [[ -e "$PF_BACKUP_DIR/config" ]]; then
    echo "FAIL: init: $PF_BACKUP_DIR is a repository already; its password comes from the escrow (RB-04)" >&2
    exit 1
  fi
  (
    umask 077
    openssl rand -hex 32 | tr -d '\n' >"$password.part"
  )
  pf_secret_finish "$password.part"
  mv "$password.part" "$password"
  echo "init: new backup password in run/secrets/restic_password (not shown)"
fi
mkdir -p "$PF_BACKUP_DIR" "$root/run/backup"
chmod 0755 "$root/run/backup"
if [[ "$(uname -s)" == Linux ]]; then
  chown "$pf_backup_uid:$pf_backup_gid" "$PF_BACKUP_DIR"
fi
chmod 0750 "$PF_BACKUP_DIR"
if [[ ! -e "$pf_policy" ]]; then
  jq -n '{keep_daily: 14, keep_weekly: 8, keep_monthly: 12, offsite: "", operation: null}' >"$pf_policy"
  chmod 0644 "$pf_policy"
fi
if [[ ! -e "$PF_BACKUP_DIR/config" ]]; then
  restic init >/dev/null
  echo "init: new repository in $PF_BACKUP_DIR"
fi
if ! restic cat config >/dev/null; then
  echo "FAIL: init: the password does not open $PF_BACKUP_DIR" >&2
  exit 1
fi
database enable
echo "init: done. Next: scripts/backup/escrow.sh show, then scripts/backup/backup.sh"
