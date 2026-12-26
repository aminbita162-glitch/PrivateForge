#!/usr/bin/env bash
# E2E driver (Phase 8 D7/D8): the CORE stack with PF_ENV=test and the mock provider
# behind the real Caddy headers, then Playwright in the pinned browser image on the
# compose network. stt and tts are the scripted ones (Phase 14 D6). The frontend dist must be built first (scripts/frontend.sh build).
# Usage: scripts/e2e.sh up|bootstrap|test|scan|zap|down
#   up         secrets/certs when absent (via sudo on Linux), build, compose up --wait
#   bootstrap  migrate, init-keys, owner, two mock model profiles, backend restart
#   test       run the suite (extra arguments go to playwright)
#   scan       no value of the suite is in a log (scripts/log_canary.sh), no sound is left
#              anywhere (scripts/audio_scan.sh)
#   zap        OWASP ZAP baseline; no alert above LOW without a line in infra/zap/waivers.txt
#   down       remove the stack and its volumes (only one started by this checkout)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
state="$root/.cache/ci/e2e"
owner_email="owner@example.test"

compose() {
  docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.e2e.yml \
    -f docker-compose.voice-fake.yml --profile core --profile voice "$@"
}
pfctl() {
  compose exec -T backend python -m app.cli.main "$@" </dev/null
}

cmd="${1:-}"
[[ $# -gt 0 ]] && shift
case "$cmd" in
  up)
    if [[ ! -f frontend/dist/index.html ]]; then
      echo "e2e: frontend/dist/index.html missing (run scripts/frontend.sh build)" >&2
      exit 1
    fi
    claim_stack
    render_run_files
    # The bind mount of the worker; the engine would create a missing directory as root.
    mkdir -p .cache/models/embedding
    build_images compose build
    compose up --detach --wait --wait-timeout 240
    ;;
  bootstrap)
    rm -rf "$state"
    mkdir -p "$state"
    pfctl migrate
    pfctl init-keys
    # The one-time password is written only to a terminal, so the command gets a pty
    # inside the container. The value is synthetic (R-069) and is never printed here.
    umask 077
    compose exec -T backend python -c \
      'import os, pty, sys; sys.exit(os.waitstatus_to_exitcode(pty.spawn(sys.argv[1:])))' \
      python -m app.cli.main admin bootstrap --email "$owner_email" </dev/null \
      | tr -d '\r' | grep -Ex '[A-Za-z0-9]{24}' >"$state/one-time"
    # Fast answers at once; Standard uses the slow mock script (stop and cancel tests).
    for profile in Fast:mock-model Standard:mock-slow; do
      pfctl models set --profile "${profile%%:*}" --model-id "${profile##*:}" --api-flavor responses \
        --context-window 32000 --max-output-tokens 1024 --price-in 0.000001 --price-out 0.000001
      pfctl models enable --profile "${profile%%:*}"
    done
    # The keys exist now: the restarted backend unlocks itself from the keyfile.
    compose restart backend
    compose up --detach --wait --wait-timeout 120
    ;;
  test)
    network="$(compose config --format json | jq -r '.networks.net_public.name')"
    docker run --rm --init --shm-size=1g --network "$network" --user "$(id -u):$(id -g)" \
      -e HOME=/tmp -e LC_ALL=C.UTF-8 -e TZ=UTC -e CI=1 \
      -e NODE_PATH=/work/frontend/node_modules \
      -e PF_BASE_URL=https://caddy:8443 -e PF_LOCKED_BASE_URL=https://caddy-locked:8443 \
      -e PF_OWNER_EMAIL="$owner_email" -e PF_E2E_STATE=/work/.cache/ci/e2e \
      -v "$root:/work" -w /work "$(pf_image playwright)" \
      node frontend/node_modules/@playwright/test/cli.js test -c tests/e2e "$@"
    ;;
  scan)
    scripts/log_canary.sh
    scripts/audio_scan.sh
    ;;
  zap)
    # Passive baseline of the real Caddy and application (Phase 17 D1, G14), without the internet:
    # the compose network has no way out.
    network="$(compose config --format json | jq -r '.networks.net_public.name')"
    report="$root/.cache/ci/zap"
    rm -rf "$report"
    mkdir -p "$report"
    chmod 0777 "$report"
    rc=0
    docker run --rm --network "$network" -v "$report:/zap/wrk" "$(pf_image zap)" \
      zap-baseline.py -t https://caddy:8443 -J report.json -I -m 1 -z "-silent" || rc=$?
    if [[ $rc -ne 0 || ! -s "$report/report.json" ]]; then
      echo "FAIL: zap: no report (exit $rc)" >&2
      exit 1
    fi
    if ! jq -e 'any(.site[]; ."@host" == "caddy")' "$report/report.json" >/dev/null; then
      echo "FAIL: zap: the application was not read" >&2
      exit 1
    fi
    waived="$(awk '!/^#/ && NF >= 2 { print $1 }' infra/zap/waivers.txt | jq -Rn '[inputs]')"
    jq -r '.site[].alerts[] | "zap: \(.riskdesc)  \(.pluginid)  \(.alert) (\(.count))"' "$report/report.json"
    jq -e --argjson waived "$waived" '
      [.site[].alerts[] | select((.riskcode | tonumber) > 1) | .pluginid] | unique as $found
      | ($found - $waived) as $new | ($waived - $found) as $unused
      | if $new != [] then error("alerts above LOW without a waiver: \($new)")
        elif $unused != [] then error("waivers that nothing needs: \($unused)") else true end' \
      "$report/report.json" >/dev/null
    echo "PASS: zap (no alert above LOW)"
    ;;
  down)
    if foreign_stack; then
      echo "FAIL: the 'pf' stack belongs to another checkout; not touching it" >&2
      exit 1
    fi
    if [[ -f "$pf_marker" ]]; then
      compose down --volumes --remove-orphans --timeout 20
      rm -f "$pf_marker"
      rm -rf "$state"
    else
      echo "down: no stack started by this checkout"
    fi
    ;;
  *)
    echo "usage: $0 up|bootstrap|test|scan|zap|down" >&2
    exit 2
    ;;
esac
