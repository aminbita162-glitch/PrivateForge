#!/usr/bin/env bash
# Shared by scripts/backup/*.sh and scripts/restore_drill.sh (Phase 16 D1 to D3).
# The sourcing script sets `root` and sources scripts/lib/stack.sh first.
# shellcheck shell=bash

load_settings PF_VPN_BIND_IP PF_BACKUP_DIR PF_EMBEDDING_MODEL
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
export PF_BACKUP_DIR="${PF_BACKUP_DIR:-${root:?}/run/backup-repository}"
export pf_policy="$root/run/backup/policy.json"
# User and group of the backup container.
export pf_backup_uid=999 pf_backup_gid=10100

if [[ "$PF_BACKUP_DIR" != /* ]]; then
  echo "FAIL: backup: PF_BACKUP_DIR must be an absolute path" >&2
  exit 1
fi

# Files below run/ belong to root on Linux, like the secrets.
backup_preflight() {
  if [[ "$(uname -s)" == Linux && "$(id -u)" -ne 0 ]]; then
    echo "FAIL: backup: on Linux this runs as root (sudo, or the crontab of root)" >&2
    exit 1
  fi
  local tool
  for tool in docker jq openssl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
      echo "FAIL: backup: required tool not found: $tool" >&2
      exit 1
    fi
  done
}

pf_compose() {
  local files=(-f docker-compose.yml -f docker-compose.backup.yml)
  if [[ -n "${PF_DRILL:-}" ]]; then files+=(-f docker-compose.drill.yml -p pfdrill); fi
  docker compose "${files[@]}" --profile core --profile maintenance "$@"
}
pf_project() {
  if [[ -n "${PF_DRILL:-}" ]]; then echo pfdrill; else echo pf; fi
}
database() { # database <command of infra/postgres/backup.sh>
  pf_compose exec -T postgres /pf/backup.sh "$@" </dev/null
}
keep_note() { # keep_note <file>: saves it beside the dump, under its own name
  local name
  name="$(basename "$1")"
  pf_compose exec -T postgres /pf/backup.sh note "$name" <"$1"
}
restic() { # restic <arguments>: backup container
  pf_compose run --rm -T --no-deps backup --no-cache "$@" </dev/null
}
pfctl() {
  pf_compose run --rm -T --no-deps pfctl "$@" </dev/null
}

private_copy() { # private_copy <file> <target>: replaces the target in one step
  local part
  part="$(mktemp "$(dirname "$2")/.part.XXXXXX")"
  cat "$1" >"$part"
  chmod 0644 "$part"
  mv "$part" "$2"
}

# Last result of a job; scripts/alerts.sh reads it.
write_status() { # write_status <backup|restore_drill> <JSON object>
  mkdir -p "$root/run/status"
  jq -c . <<<"$2" >"$root/run/status/.$1.part"
  chmod 0644 "$root/run/status/.$1.part"
  mv "$root/run/status/.$1.part" "$root/run/status/$1.json"
}
utc_now() {
  date -u +%Y-%m-%dT%H:%M:%SZ
}
