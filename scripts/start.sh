#!/usr/bin/env bash
# Start the Core stack for daily use. Usage: scripts/start.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

if [[ $# -gt 0 ]]; then
  echo "usage: $0" >&2
  exit 2
fi
if ! docker info >/dev/null 2>&1; then
  echo "start: Docker is not running; start it and run this script again" >&2
  exit 1
fi
load_settings PF_VPN_BIND_IP
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"

lock=frontend/package-lock.json
installed=frontend/node_modules/.package-lock.json
dist=frontend/dist/index.html
sources=(frontend/src frontend/public frontend/index.html frontend/vite.config.ts
  frontend/tsconfig.json frontend/package.json "$lock")
if [[ ! -f "$dist" || -n "$(find "${sources[@]}" -newer "$dist" -print -quit)" ]]; then
  if [[ ! -f "$installed" || "$lock" -nt "$installed" ]]; then
    scripts/frontend.sh install
  fi
  scripts/frontend.sh build
else
  echo "start: frontend/dist is up to date"
fi

scripts/up.sh

cat <<EOF

PrivateForge is running: https://$PF_VPN_BIND_IP
Stop it (all data stays):
  PF_VPN_BIND_IP=$PF_VPN_BIND_IP docker compose --profile core down
EOF
