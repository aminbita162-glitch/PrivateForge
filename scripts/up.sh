#!/usr/bin/env bash
# Starts the CORE stack (Phase 3 D2): preflight -> render secrets -> certs ->
# docker compose --profile core up --wait (images are built from digest-pinned bases).
# Secrets and certificates are rendered only when absent (both scripts refuse to
# overwrite). PF_VPN_BIND_IP must be set (DEV: 127.0.0.1; see .env.example).
# The frontend dist (frontend/dist) must be built first (scripts/frontend.sh build).
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

if [[ -f .env ]]; then
  # Only the non-secret compose settings of .env.example are read here.
  while IFS='=' read -r key value; do
    case "$key" in
      PF_VPN_BIND_IP | PF_DOMAIN | PF_VPN_IFACE | PF_MONTHLY_BUDGET_USD | PF_EMBEDDING_MODEL | \
        PF_STT_MODEL | PF_PERSIAN_VOICE)
        if [[ -z "${!key:-}" ]]; then export "$key=$value"; fi
        ;;
    esac
  done < <(grep -E '^PF_[A-Z_]+=' .env)
fi
if [[ -z "${PF_VPN_BIND_IP:-}" ]]; then
  echo "up: PF_VPN_BIND_IP is not set (DEV: export PF_VPN_BIND_IP=127.0.0.1)" >&2
  exit 1
fi
if [[ "$PF_VPN_BIND_IP" == 0.0.0.0 ]]; then
  echo "up: PF_VPN_BIND_IP must not be 0.0.0.0" >&2
  exit 1
fi
if [[ ! -f frontend/dist/index.html ]]; then
  echo "up: frontend/dist/index.html missing (run scripts/frontend.sh build)" >&2
  exit 1
fi

scripts/preflight_net.sh
if [[ ! -e run/secrets/db_password ]]; then
  scripts/render_secrets.sh
else
  echo "up: run/secrets present (not regenerated)"
fi
if [[ ! -e run/certs/ca.pem ]]; then
  scripts/gen_certs.sh
else
  echo "up: run/certs present (not regenerated)"
fi
# The bind mount of the worker; the engine would create a missing directory as root.
mkdir -p .cache/models/embedding
build_images docker compose --profile core build
docker compose --profile core up --detach --wait --wait-timeout 240
docker compose --profile core ps --format 'table {{.Service}}\t{{.Status}}'
