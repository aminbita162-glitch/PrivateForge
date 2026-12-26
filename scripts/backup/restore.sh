#!/usr/bin/env bash
# Restores database and files from the repository into EMPTY volumes (Phase 16 D3, RB-04). The
# database is the verified base backup with all WAL that was archived after it. It never writes
# over data: existing volumes stop it. Needs run/secrets with the password and the KEK from the
# escrow (scripts/backup/escrow.sh write). Afterwards postgres runs; scripts/up.sh starts the rest.
# With PF_DRILL=1 it works on the project of scripts/restore_drill.sh.
# Usage: scripts/backup/restore.sh [--snapshot ID]   (default: the newest daily snapshot and the
#        newest WAL; an older snapshot is restored as it was)   Linux: as root.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
backup_preflight

wanted=latest
if [[ $# -eq 2 && "$1" == --snapshot && "$2" =~ ^[0-9a-f]{8,64}$ ]]; then
  wanted="$2"
elif [[ $# -ne 0 ]]; then
  echo "usage: $0 [--snapshot ID]" >&2
  exit 2
fi
fail() {
  echo "FAIL: restore: $1" >&2
  exit 1
}
reader() {
  pf_compose run --rm -T --no-deps restore --no-cache --no-lock "$@" </dev/null
}
sql() {
  pf_compose exec -T postgres psql --no-psqlrc --quiet --tuples-only --no-align -v ON_ERROR_STOP=1 \
    --username postgres --dbname postgres --command "$1" </dev/null
}

project="$(pf_project)"
for volume in pg_data pg_backup files_data; do
  if docker volume inspect "${project}_$volume" >/dev/null 2>&1; then
    fail "the volume ${project}_$volume exists; a restore needs an empty installation (RB-04)"
  fi
done
[[ -e "$PF_BACKUP_DIR/config" ]] || fail "$PF_BACKUP_DIR is no repository"
if ! reader cat config >/dev/null 2>&1; then
  fail "the backup password from the escrow does not open the repository"
fi

if [[ "$wanted" == latest ]]; then
  daily="$(reader snapshots --json --tag daily --latest 1 --group-by tags | jq -c '[.[].snapshots[]] | max_by(.time)')"
else
  daily="$(reader snapshots --json "$wanted" | jq -c '.[0] | select(.tags | index("daily"))')"
fi
[[ -n "$daily" && "$daily" != null ]] || fail "no such daily snapshot"
echo "restore: snapshot $(jq -r '.id[0:8] + " of " + .time[0:19]' <<<"$daily")"
reader restore --quiet "$(jq -r .id <<<"$daily")" --target / \
  --include /backup/postgres --include /backup/files
if [[ "$wanted" == latest ]]; then
  wal="$(reader snapshots --json --tag wal --latest 1 --group-by tags | jq -c '[.[].snapshots[]] | max_by(.time)')"
  if jq -e --argjson daily "$daily" '. != null and .time > $daily.time' >/dev/null <<<"$wal"; then
    echo "restore: WAL $(jq -r '.id[0:8] + " of " + .time[0:19]' <<<"$wal")"
    reader restore --quiet "$(jq -r .id <<<"$wal")" --target / --include /backup/postgres/wal
  fi
fi

pf_compose run --rm -T --no-deps --entrypoint /pf/backup.sh postgres restore </dev/null
echo "restore: checksums of the base backup are right"
pf_compose up --detach --wait --wait-timeout 1800 --no-deps postgres
for _ in $(seq 1 3600); do
  recovering="$(sql "SELECT pg_is_in_recovery()")" || recovering=t
  if [[ "$recovering" == f ]]; then break; fi
  sleep 0.5
done
[[ "$recovering" == f ]] || fail "the database is still replaying WAL"
sql "ALTER SYSTEM RESET restore_command"
sql "ALTER SYSTEM RESET recovery_target_timeline"
# The roles come with the old passwords; this installation has its own.
pf_compose exec -T postgres bash /docker-entrypoint-initdb.d/20-init-roles.sh </dev/null
echo "restore: done; the database is up. Notes beside the dump: $(pf_compose exec -T postgres \
  ls /var/lib/postgresql/backup/notes </dev/null | tr '\n' ' ')(RB-04)"
