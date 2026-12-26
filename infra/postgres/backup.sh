#!/usr/bin/env bash
# The database side of the backup (Phase 16 D1). Runs inside the postgres container as the
# database user; scripts/backup/*.sh on the host call it. The volume pf_pg_backup is a staging
# area: scripts/backup/ copies it to the encrypted repository.
#   archive <path> <name>  archive_command of the server. Until `enable` ran nobody would ever
#                          remove the segments, so they are not kept.
#   enable                 from now on WAL is kept
#   note <name>            keeps a small file from stdin beside the dump (policy.json, kek.meta)
#   base                   pg_dump (custom format) and pg_basebackup of now, then verified
#   wal                    ends the current segment and waits until it is archived
#   prune                  removes the WAL that the last base backup does not need
#   restore                empty data directory <- base backup, WAL is replayed at the next start
set -euo pipefail
umask 077
home=/var/lib/postgresql
stage="$home/backup"
wal="$home/wal"
data="$home/data"

fail() {
  echo "FAIL: postgres backup: $1" >&2
  exit 1
}
sql() {
  psql --no-psqlrc --quiet --tuples-only --no-align -v ON_ERROR_STOP=1 \
    --username postgres --dbname postgres --command "$1"
}

case "${1:-}" in
  archive)
    if [[ ! -e "$wal/enabled" ]]; then exit 0; fi
    if [[ -e "$wal/$3" ]]; then
      # The server asks again after a crash; the same content is fine, another one never.
      cmp --silent "$2" "$wal/$3"
      exit
    fi
    cp "$2" "$wal/.$3.part"
    sync "$wal/.$3.part"
    mv "$wal/.$3.part" "$wal/$3"
    ;;
  enable)
    mkdir -p "$stage" "$wal"
    : >"$wal/enabled"
    ;;
  note)
    [[ "${2:-}" =~ ^[a-z.]+$ ]] || fail "not a name"
    mkdir -p "$stage/notes"
    cat >"$stage/notes/$2"
    ;;
  base)
    [[ -e "$wal/enabled" ]] || fail "not enabled (scripts/backup/init.sh)"
    rm -rf "$stage/next"
    mkdir "$stage/next"
    pg_dump --username postgres --format custom --file "$stage/next/pf.dump" pf
    pg_basebackup --username postgres --pgdata "$stage/next/base" --format plain \
      --wal-method fetch --checkpoint fast --manifest-checksums SHA256
    pg_verifybackup --quiet "$stage/next/base"
    rm -rf "$stage/current"
    mv "$stage/next" "$stage/current"
    ;;
  wal)
    [[ -e "$wal/enabled" ]] || fail "not enabled (scripts/backup/init.sh)"
    segment="$(sql "SELECT pg_walfile_name(pg_switch_wal())")"
    for _ in $(seq 1 120); do
      # Nothing was written since the last switch: that segment is archived already.
      if [[ "$(sql "SELECT left(last_archived_wal, 24) >= '$segment' FROM pg_stat_archiver")" == t ]]; then
        exit 0
      fi
      sleep 0.5
    done
    fail "the server does not archive its WAL"
    ;;
  prune)
    first="$(sed -n 's/^START WAL LOCATION: .*(file \([0-9A-F]\{24\}\))$/\1/p' "$stage/current/base/backup_label")"
    [[ -n "$first" ]] || fail "the base backup has no start"
    pg_archivecleanup "$wal" "$first"
    ;;
  restore)
    [[ -z "$(ls -A "$data")" ]] || fail "the data directory is not empty"
    pg_verifybackup --quiet "$stage/current/base" || fail "the base backup is damaged"
    cp -a "$stage/current/base/." "$data/"
    chmod 0700 "$data"
    {
      echo "restore_command = 'cp $wal/%f %p'"
      echo "recovery_target_timeline = 'latest'"
    } >>"$data/postgresql.auto.conf"
    : >"$data/recovery.signal"
    ;;
  *)
    echo "usage: $0 archive|enable|note|base|wal|prune|restore" >&2
    exit 2
    ;;
esac
