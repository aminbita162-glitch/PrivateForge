#!/usr/bin/env bash
# E2E harness driver (Phase 8 D7/D8): the CORE stack with PF_ENV=test and
# PF_PROVIDER_MODE=mock behind the real Caddy headers, then Playwright in the
# pinned browser image. Playwright talks to caddy over the internal network,
# so no port is published and no host networking is involved.
# Usage: scripts/e2e.sh up|bootstrap|test|down
#   up        render secrets/certs (if missing), build the SPA, compose up --wait
#   bootstrap migrate, bootstrap the owner, enable a model profile
#   test      run the Playwright suite inside the pinned image
#   down      compose down -v
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"

export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
export PF_DOMAIN="${PF_DOMAIN:-localhost}"

compose=(docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.e2e.yml)
owner_email="owner@example.test"

case "${1:-}" in
  up)
    [[ -f run/secrets/kek_keyfile ]] || scripts/render_secrets.sh
    [[ -f run/certs/caddy/fullchain.pem ]] || scripts/gen_certs.sh
    scripts/frontend.sh build
    "${compose[@]}" --profile core up -d --wait
    ;;
  bootstrap)
    "${compose[@]}" exec -T backend python -m app.cli.main migrate
    # The CLI prints the one-time password only on an interactive terminal;
    # compose exec allocates a tty exactly for that. The value is synthetic
    # test data (R-069) and stays in the gitignored run/ directory.
    one_time="$("${compose[@]}" exec backend python -m app.cli.main admin bootstrap "$owner_email" | tail -n 1)"
    printf '%s' "$one_time" > run/e2e-one-time.txt
    # A profile cannot be enabled before model id and prices exist (B7).
    "${compose[@]}" exec -T backend python -m app.cli.main models set --profile Fast \
      --model-id mock-model --api-flavor responses \
      --context-window 32000 --max-output-tokens 4096 \
      --price-in 0.000001 --price-out 0.000001
    "${compose[@]}" exec -T backend python -m app.cli.main models enable --profile Fast
    ;;
  test)
    # Synthetic test value (R-069): format-valid, never a real secret.
    test_password="$(openssl rand -hex 16)Aa1!"
    image="$(pf_image playwright)"
    network="$("${compose[@]}" --profile core config --format json \
      | jq -r '.networks | to_entries[] | select(.key == "net_public") | .value.name')"
    docker run --rm \
      -e NODE_PATH=/work/frontend/node_modules \
      -e PF_BASE_URL=https://caddy:8443 \
      -e PF_LOCKED_BASE_URL=https://caddy-locked:8443 \
      -e PF_OWNER_EMAIL="$owner_email" \
      -e PF_OWNER_NEW_PASSWORD="$test_password" \
      -e PF_OWNER_ONE_TIME="$(cat run/e2e-one-time.txt)" \
      -v "$root:/work" -w /work --user "$(id -u):$(id -g)" -e HOME=/tmp \
      --network "$network" \
      "$image" node /work/frontend/node_modules/playwright/cli.js test -c tests/e2e
    ;;
  down)
    "${compose[@]}" --profile core down -v
    ;;
  *)
    echo "usage: $0 up|bootstrap|test|down" >&2
    exit 2
    ;;
esac