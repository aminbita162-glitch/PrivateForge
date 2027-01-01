#!/usr/bin/env bash
# One command for daily use (Phase 18 A): builds the frontend when it is missing or older than its
# sources, then starts the CORE stack with the local model server beside it.
# scripts/up.sh does the preflight, renders secrets and certificates when they are absent, and runs
# docker compose --profile core up --detach --wait.
# The profile "Local" gets the newest installed model unless it is enabled already. A model is never
# downloaded here: the owner chooses it (scripts/fetch_models.sh --local-model, RB-07 section 4).
# Usage: scripts/start.sh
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

pfctl() {
  docker compose --profile core exec -T backend python -m app.cli.main "$@" </dev/null
}

# -- frontend ---------------------------------------------------------------------
lock=frontend/package-lock.json
installed=frontend/node_modules/.package-lock.json
dist=frontend/dist/index.html
sources=(frontend/src frontend/public frontend/index.html frontend/vite.config.ts
  frontend/tsconfig.json frontend/package.json "$lock")
if [[ ! -f "$dist" || -n "$(find "${sources[@]}" -newer "$dist")" ]]; then
  if [[ ! -f "$installed" || "$lock" -nt "$installed" ]]; then
    scripts/frontend.sh install
  fi
  scripts/frontend.sh build
else
  echo "start: frontend/dist is up to date"
fi

# -- stack ------------------------------------------------------------------------
scripts/up.sh
pfctl migrate

# -- local model ------------------------------------------------------------------
# The server belongs to the profile "full"; with --no-deps nothing else of that profile starts.
build_images docker compose --profile full build ollama
docker compose --profile full up --detach --no-build --wait --wait-timeout 120 --no-deps ollama
if grep -q '^Local: enabled ' < <(pfctl models list); then
  echo "start: the profile Local is enabled (not changed)"
else
  models="$(docker compose --profile full exec -T ollama ollama list </dev/null | awk 'NR > 1 { print $1 }')"
  model="${models%%$'\n'*}"
  if [[ -n "$model" ]]; then
    # The smallest window that the server uses; it cuts longer input without a word.
    pfctl models set --profile Local --model-id "$model" --context-window 4096 --max-output-tokens 1024
    pfctl models enable --profile Local
    pfctl models check
  else
    echo "start: no local model is installed. Choose one, then run:"
    echo "  PF_VPN_BIND_IP=$PF_VPN_BIND_IP scripts/fetch_models.sh --local-model <name>"
    echo "  scripts/start.sh"
  fi
fi

# -- what to do next --------------------------------------------------------------
health="$(curl -sS --fail --proto '=https' --max-time 10 --cacert run/certs/ca.pem \
  --resolve "localhost:443:$PF_VPN_BIND_IP" https://localhost/api/v1/health)"
if [[ "$health" == *'"keys":"locked"'* ]]; then
  cat <<EOF

The keys are locked. On the very first start, create them and the owner account once:
  export PF_VPN_BIND_IP=$PF_VPN_BIND_IP
  docker compose --profile core exec backend python -m app.cli.main init-keys
  docker compose --profile core exec backend python -m app.cli.main admin bootstrap --email <address>
  docker compose --profile core restart backend
EOF
fi
cat <<EOF

PrivateForge is running: https://$PF_VPN_BIND_IP
Stop it (all data stays):
  PF_VPN_BIND_IP=$PF_VPN_BIND_IP docker compose --profile core --profile full down
EOF
