#!/usr/bin/env bash
# Restore drill (Phase 16 D3, G24, V14): proves that the repository and the escrow alone bring the
# installation back. A compose project of its own ("pfdrill": new volumes, secrets, certificates and
# an internal network) is made beside whatever runs here, filled from the repository, checked and
# removed again:
#   1. backup password and KEK come from the escrow text and from nowhere else
#   2. database: checksums of the base backup, WAL replayed, schema and grants, both audit chains
#   3. the dump of the same snapshot can be restored as well, and its audit chain is intact
#   4. 10 random conversations and files are decrypted, the lexical index is built from nothing
#   5. the backend starts on it and unlocks, and the files volume has its owner and mode
#   6. all of it within PF_DRILL_LIMIT_S (default 1800 s, B10 S4)
# On another machine: check out the repository, connect the disk with the backups, set
# PF_BACKUP_DIR and run the same command (RB-04, docs/verify.md V14).
# Report: run/status/restore_drill.json; a failed or old drill is an alert.
# Usage: scripts/restore_drill.sh --escrow FILE|-   (once a month; Linux: as root)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
backup_preflight
export PF_DRILL=1
limit="${PF_DRILL_LIMIT_S:-1800}"
if [[ $# -ne 2 || "$1" != --escrow || ! "$limit" =~ ^[0-9]+$ ]]; then
  echo "usage: $0 --escrow FILE|-" >&2
  exit 2
fi

work="$root/run/drill"
reason="the drill stopped"
# The project has only what an earlier drill left behind.
clean() {
  pf_compose down --volumes --remove-orphans --timeout 10 >/dev/null 2>&1 || true
  rm -rf "$work"
}
finish() {
  local rc=$?
  if [[ $rc -ne 0 ]]; then
    pf_compose logs --no-color --tail 30 postgres backend 2>/dev/null || true
    write_status restore_drill "$(jq -cn --arg at "$(utc_now)" --arg reason "$reason" \
      '{ok: false, at: $at, reason: $reason}')"
    echo "FAIL: restore_drill: $reason" >&2
  fi
  clean
}
trap finish EXIT
step() {
  reason="$1"
  echo "drill: $1"
}

# Secrets first, so that a typing error in the escrow costs nothing.
clean
mkdir -p "$work/secrets"
step "new secrets and certificates"
scripts/render_secrets.sh --dir "$work/secrets" >/dev/null
scripts/gen_certs.sh --dir "$work/certs" >/dev/null
step "secrets from the escrow"
rm -f "$work/secrets/kek_keyfile"
scripts/backup/escrow.sh write "$2" "$work/secrets"
if [[ ! -e "$work/secrets/kek_keyfile" ]]; then
  reason="the escrow has a passphrase and no key file; use RB-04 section 4"
  exit 1
fi
step "images"
ensure_alerts_dir
build_images pf_compose build --quiet backend

started=$SECONDS
step "database and files from the repository"
scripts/backup/restore.sh
step "schema, roles and grants"
pfctl db-check
step "KEK from the escrow opens the keys"
pfctl keys check
step "both audit chains"
pfctl audit verify
step "decryption of samples, lexical index"
samples="$(pfctl restore-check --samples 10 | tail -n 1)"
jq -e '.conversations > 0 and .index_entries > 0' >/dev/null <<<"$samples"
step "backend on the restored data"
pf_compose up --detach --wait --wait-timeout 300 --no-deps backend
health="$(pf_compose exec -T backend python -c \
  "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=5).read().decode())" </dev/null)"
[[ "$health" == '{"status":"ok","db":"ok","keys":"unlocked"}' ]]
[[ "$(pf_compose exec -T backend stat -c '%u:%g %a' /var/lib/pf/files /var/lib/pf/files/q </dev/null | sort -u)" == "10001:10100 2770" ]]
seconds=$((SECONDS - started))

step "the dump of the same snapshot"
in_postgres() {
  pf_compose exec -T postgres "$@" </dev/null
}
in_postgres createdb --username postgres --owner pf_owner pf_dump_check
in_postgres pg_restore --username postgres --exit-on-error --dbname pf_dump_check \
  /var/lib/postgresql/backup/current/pf.dump
pf_compose run --rm -T --no-deps -e PF_DB_NAME=pf_dump_check pfctl audit verify </dev/null

step "time limit of $limit s"
[[ $seconds -le $limit ]]
report="$(jq -cn --arg at "$(utc_now)" --argjson seconds "$seconds" --argjson limit "$limit" \
  --argjson samples "$samples" \
  '{ok: true, at: $at, seconds: $seconds, limit_seconds: $limit, samples: $samples}')"
write_status restore_drill "$report"
echo "PASS: restore_drill: $report"
