#!/usr/bin/env bash
# Shared helpers for files under run/ that containers read (C1.5): on Linux the
# file gets group PF_SECRETS_GID (default 10100; compose group_add uses 10100) and
# mode 0440, which needs root or membership of that group. On macOS Docker
# Desktop ownership is not enforced the same way (documented DEV relaxation):
# mode 0440, owner's group.
# shellcheck shell=bash

pf_secrets_gid() {
  printf '%s\n' "${PF_SECRETS_GID:-10100}"
}

# Fails (return 1) on Linux when group ownership cannot be set.
pf_secret_preflight() {
  local gid
  gid="$(pf_secrets_gid)"
  if [[ ! "$gid" =~ ^[0-9]+$ ]]; then
    echo "PF_SECRETS_GID must be numeric" >&2
    return 1
  fi
  if [[ "$(uname -s)" != Linux ]]; then
    return 0
  fi
  if [[ "$(id -u)" -eq 0 ]]; then
    return 0
  fi
  local g
  for g in $(id -G); do
    if [[ "$g" == "$gid" ]]; then
      return 0
    fi
  done
  echo "Linux: setting group $gid on secret files needs root or membership of group $gid" >&2
  echo "       (run with sudo, see docs/runbooks/rb-07-egress-maintenance.md)" >&2
  return 1
}

# pf_secret_finish <file>: group + mode 0440 (Linux) or mode 0440 (other).
pf_secret_finish() {
  local file="$1"
  if [[ "$(uname -s)" == Linux ]]; then
    chgrp "$(pf_secrets_gid)" "$file"
  fi
  chmod 0440 "$file"
}
