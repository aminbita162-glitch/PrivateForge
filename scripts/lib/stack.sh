#!/usr/bin/env bash
# Shared guards of the scripts that start the "pf" compose stack (net.sh, e2e.sh).
# The sourcing script sets `root` (absolute repository path) first.
# shellcheck shell=bash

# Marks a stack (and its volumes) as started by this checkout.
pf_marker="${root:?}/.cache/ci/net-owned"

# Runs a command as root on Linux: group 10100 on secret files needs it (KG-013).
as_root() {
  if [[ "$(uname -s)" == Linux && "$(id -u)" -ne 0 ]]; then
    # git refuses a repository owned by another user unless it is a safe.directory.
    sudo -n env "PATH=$PATH" "PF_DOMAIN=${PF_DOMAIN:-}" "PF_VPN_IFACE=${PF_VPN_IFACE:-}" GIT_CONFIG_COUNT=1 \
      GIT_CONFIG_KEY_0=safe.directory "GIT_CONFIG_VALUE_0=$root" "$@"
  else
    "$@"
  fi
}

foreign_stack() {
  local dirs
  dirs="$(docker ps -a --filter label=com.docker.compose.project=pf \
    --format '{{.Label "com.docker.compose.project.working_dir"}}' | sort -u)"
  [[ -n "$dirs" && "$dirs" != "$root" ]]
}

# Refuses to touch a stack or volumes of another checkout, then sets the marker.
claim_stack() {
  if foreign_stack; then
    echo "FAIL: a 'pf' compose stack from another checkout exists; not touching it" >&2
    return 1
  fi
  if [[ ! -f "$pf_marker" && -n "$(docker volume ls -q --filter label=com.docker.compose.project=pf)" ]]; then
    echo "FAIL: 'pf' volumes exist that this checkout did not create; not touching them" >&2
    return 1
  fi
  mkdir -p "$(dirname "$pf_marker")"
  : >"$pf_marker"
}

# Builds images. The builds fetch files whose SHA-256 is pinned; a source that answers with an
# error page fails that check, so a failed build is tried again. A wrong pin fails every time.
build_images() {
  local attempt
  for attempt in 1 2 3; do
    if "$@"; then return 0; fi
    echo "build: attempt $attempt of 3 failed" >&2
    if [[ "$attempt" -lt 3 ]]; then sleep $((attempt * 20)); fi
  done
  return 1
}

# Renders secrets and certificates when they are absent (both scripts refuse to overwrite).
render_run_files() {
  if [[ ! -e "$root/run/secrets/db_password" ]]; then
    as_root scripts/render_secrets.sh
  fi
  if [[ ! -e "$root/run/certs/ca.pem" ]]; then
    as_root scripts/gen_certs.sh
  fi
}
