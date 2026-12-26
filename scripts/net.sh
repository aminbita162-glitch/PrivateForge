#!/usr/bin/env bash
# CI job "net" steps (Phase 3 D6), identical locally (scripts/ci_local.sh) and in CI.
# Usage: scripts/net.sh tools|lint|up|voice|nft|egress|smoke|observe|db|logs|down|local-only|restore-drill|chaos
#   tools   host tools present (CI runner: missing htpasswd/nft are installed with apt)
#   lint    docker compose config (hermetic env), negative control, policy tests
#   up      secrets/certs (via sudo on Linux when needed) then scripts/up.sh
#   voice   builds the voice images, checks them without models and without a network, then
#           starts stt and tts with scripted engines beside the stack (Phase 14 D6)
#   nft     Linux: render infra/nft/pf.nft and load it (sudo nft); other hosts: SKIP-DEV
#   egress  tests/net/egress_test.sh (with --require-linux on Linux)
#   smoke   tests/net/smoke_test.sh
#   observe Prometheus, Loki and Grafana of the FULL profile beside the stack, then
#           tests/net/observe_test.sh (Phase 15 D2)
#   db      V4 secret files, pfctl migrate + db-check, tests/db, tests/crypto and
#           tests/auth, tests/chat and the overhead benchmark against the compose postgres (G32); scratch databases are
#           created for the migration cycle and the crypto, auth and chat suites
#   logs    collect squid/unbound logs into .cache/ci/net-logs; kept only if secret-free
#   local-only  tests/net/local_only_capture.sh on a stack of its own (CI job "local-only")
#   restore-drill  tests/net/restore_test.sh: backup, escrow and restore with little data on a
#           stack of its own (CI job "restore-drill", Phase 16 D3)
#   chaos   tests/chaos/chaos_test.sh: CH-1 to CH-11 on a stack of its own (CI job "chaos", Phase 17 D2)
#   down    docker compose down -v (only a stack this checkout started) and nft cleanup
# Safety: a "pf" stack, or "pf" volumes, from another checkout are never touched.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
marker="$pf_marker"
config="$root/.cache/ci/compose-config.json"
full_config="$root/.cache/ci/compose-config-full.json"
voice_config="$root/.cache/ci/compose-config-voice.json"
backup_config="$root/.cache/ci/compose-config-backup.json"
logs="$root/.cache/ci/net-logs"
linux=0
[[ "$(uname -s)" == Linux ]] && linux=1

compose_hermetic() {
  docker compose --env-file /dev/null "$@"
}

cmd="${1:-}"
case "$cmd" in
  tools)
    missing=()
    for tool in docker openssl htpasswd curl git; do
      command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
    done
    if [[ $linux -eq 1 ]] && ! command -v nft >/dev/null 2>&1; then
      missing+=(nft)
    fi
    if [[ ${#missing[@]} -gt 0 && $linux -eq 1 && "${CI:-}" == true ]]; then
      pkgs=()
      for tool in "${missing[@]}"; do
        case "$tool" in
          htpasswd) pkgs+=(apache2-utils) ;;
          nft) pkgs+=(nftables) ;;
          *) pkgs+=("$tool") ;;
        esac
      done
      sudo -n apt-get update -qq
      sudo -n apt-get install -y -qq --no-install-recommends "${pkgs[@]}"
      missing=()
    fi
    if [[ ${#missing[@]} -gt 0 ]]; then
      echo "FAIL: missing host tools: ${missing[*]}" >&2
      exit 1
    fi
    docker compose version
    openssl version
    if [[ $linux -eq 1 ]]; then
      nft --version
      # Diagnostics for the C1.3 forward rules: with br_netfilter active, traffic
      # between containers on one bridge also traverses the inet forward hook.
      echo "br_netfilter loaded: $(grep -c '^br_netfilter ' /proc/modules || true)"
      sysctl net.bridge.bridge-nf-call-iptables 2>/dev/null || echo "net.bridge.bridge-nf-call-iptables: n/a"
    fi
    echo "PASS: host tools present"
    ;;
  lint)
    mkdir -p "$root/.cache/ci"
    compose_hermetic --profile core config --quiet
    if env -u PF_VPN_BIND_IP docker compose --env-file /dev/null --profile core config --quiet 2>/dev/null; then
      echo "FAIL: compose config rendered without PF_VPN_BIND_IP" >&2
      exit 1
    fi
    echo "PASS: compose refuses to render without PF_VPN_BIND_IP"
    compose_hermetic --profile core config --format json >"$config"
    compose_hermetic --profile full config --format json >"$full_config"
    compose_hermetic --profile core --profile voice config --format json >"$voice_config"
    compose_hermetic -f docker-compose.yml -f docker-compose.backup.yml --profile core \
      --profile maintenance config --format json >"$backup_config"
    pf_container python none . env PF_COMPOSE_CONFIG=/work/.cache/ci/compose-config.json \
      PF_COMPOSE_FULL_CONFIG=/work/.cache/ci/compose-config-full.json \
      PF_COMPOSE_VOICE_CONFIG=/work/.cache/ci/compose-config-voice.json \
      PF_COMPOSE_BACKUP_CONFIG=/work/.cache/ci/compose-config-backup.json \
      "PF_COMPOSE_HOST_ROOT=$root" PYTHONPATH=/work/backend /work/.cache/ci/venv/bin/python -m pytest \
      -c tests/pytest.ini --rootdir tests tests/infra tests/net tests/contract
    ;;
  up)
    claim_stack
    render_run_files
    scripts/up.sh
    ;;
  voice)
    if [[ ! -f "$marker" ]]; then
      echo "FAIL: net voice: the stack is not up (scripts/net.sh up)" >&2
      exit 1
    fi
    build_images docker compose --profile voice build stt tts
    for svc in stt tts; do
      # The image carries the compose project label; without it this is no part of the stack.
      docker run --rm --network none --read-only --tmpfs /tmp --cap-drop ALL \
        --label com.docker.compose.project= -e PYTHONPATH=/voice \
        -v "$root/tests/net/voice_image_check.py:/check.py:ro" \
        --entrypoint python "pf-$svc:local" /check.py "$svc"
    done
    docker compose -f docker-compose.yml -f docker-compose.voice-fake.yml --profile voice \
      up --detach --wait --wait-timeout 120 --no-deps stt tts
    ;;
  nft)
    if [[ $linux -eq 0 ]]; then
      echo "SKIP-DEV(needs Linux host): nftables ruleset not loaded on $(uname -s)"
      exit 0
    fi
    if ! command -v nft >/dev/null 2>&1; then
      echo "FAIL: nft not installed (scripts/net.sh tools)" >&2
      exit 1
    fi
    # run/ is root-owned on Linux once secrets are rendered (group 10100), so the
    # ruleset is rendered as root too.
    as_root scripts/render_nft.sh
    iface="${PF_VPN_IFACE:-tailscale0}"
    if ! grep -qF "iifname != \"$iface\" ct status dnat" run/nft/pf.nft; then
      echo "FAIL: rendered ruleset does not use VPN interface $iface" >&2
      exit 1
    fi
    as_root nft -c -f run/nft/pf.nft
    as_root nft -f run/nft/pf.nft
    as_root nft list table inet pf
    echo "V2 bridges present:"
    ip -br link show type bridge | awk '$1 ~ /^br-pf-/ { print "  " $1 }'
    ;;
  egress)
    if [[ $linux -eq 1 ]]; then
      tests/net/egress_test.sh --require-linux --require-voice
    else
      tests/net/egress_test.sh --require-voice
    fi
    ;;
  local-only)
    if [[ $linux -eq 1 ]]; then
      tests/net/local_only_capture.sh --require-linux
    else
      tests/net/local_only_capture.sh
    fi
    ;;
  restore-drill)
    tests/net/restore_test.sh
    ;;
  chaos)
    tests/chaos/chaos_test.sh
    ;;
  smoke)
    tests/net/smoke_test.sh
    ;;
  observe)
    if [[ ! -f "$marker" ]]; then
      echo "FAIL: net observe: the stack is not up (scripts/net.sh up)" >&2
      exit 1
    fi
    build_images docker compose --profile full pull --policy missing prometheus loki grafana
    docker compose --profile full up --detach --wait --wait-timeout 180 --no-deps prometheus loki grafana
    tests/net/observe_test.sh
    ;;
  db)
    if [[ ! -f "$marker" ]]; then
      echo "FAIL: net db: the stack is not up (scripts/net.sh up)" >&2
      exit 1
    fi
    # V4: the live secret tree must be group 10100 mode 0440 (Linux).
    scripts/check_secret_files.sh
    image="$(pf_image python)"
    if ! docker network inspect pf_net_data >/dev/null 2>&1; then
      echo "FAIL: net db: compose network pf_net_data not found" >&2
      exit 1
    fi
    scratch="pf_migrate_test"
    crypto="pf_crypto_test"
    authdb="pf_auth_test"
    chatdb="pf_chat_test"
    db_env=(
      -e PF_DB_HOST=postgres -e PF_DB_PORT=5432 -e PF_DB_NAME=pf -e PF_DB_USER=pf_app
      -e PF_DB_PASSWORD_FILE=/work/run/secrets/db_password
      -e PF_DB_CA_FILE=/work/run/certs/ca.pem
      -e PF_REDACTOR_MODEL=/work/.cache/models/en_core_web_md
    )
    # Phase 10: the worker pool of the redactor loads the pinned language model.
    scripts/fetch_models.sh en_core_web_md
    db_run() {
      docker run --rm --network pf_net_data --user "$(id -u):$(id -g)" --group-add 10100 \
        -e HOME=/tmp -e LC_ALL=C.UTF-8 -e TZ=UTC -e PYTHONDONTWRITEBYTECODE=1 \
        "${db_env[@]}" -v "$root:/work" "$@"
    }
    psql_root() {
      docker compose --profile core exec -T postgres psql --no-psqlrc --quiet \
        --username postgres --dbname postgres "$@"
    }
    psql_root -c "DROP DATABASE IF EXISTS $scratch" -c "CREATE DATABASE $scratch OWNER pf_owner"
    psql_root -c "DROP DATABASE IF EXISTS $crypto" -c "CREATE DATABASE $crypto OWNER pf_owner"
    psql_root -c "DROP DATABASE IF EXISTS $authdb" -c "CREATE DATABASE $authdb OWNER pf_owner"
    psql_root -c "DROP DATABASE IF EXISTS $chatdb" -c "CREATE DATABASE $chatdb OWNER pf_owner"
    rc=0
    db_run -w /work/backend "$image" /work/.cache/ci/venv/bin/python -m app.cli.main migrate || rc=$?
    db_run -w /work/backend "$image" /work/.cache/ci/venv/bin/python -m app.cli.main db-check || rc=$?
    db_run -e "PF_TEST_MIGRATION_DB=$scratch" -e PYTHONPATH=/work/backend -w /work "$image" \
      /work/.cache/ci/venv/bin/python -m pytest -c tests/pytest.ini --rootdir tests tests/db || rc=$?
    # Phase 5 D4: the crypto suite runs against its own migrated scratch database.
    db_run -e PF_DB_NAME="$crypto" -w /work/backend "$image" \
      /work/.cache/ci/venv/bin/python -m app.cli.main migrate || rc=$?
    db_run -e "PF_CRYPTO_TEST_DB=$crypto" -e PYTHONPATH=/work/backend -w /work "$image" \
      /work/.cache/ci/venv/bin/python -m pytest -c tests/pytest.ini --rootdir tests tests/crypto || rc=$?
    # Phase 6 D5: login flow, single-use values, audit chain stress and tampering.
    db_run -e PF_DB_NAME="$authdb" -w /work/backend "$image" \
      /work/.cache/ci/venv/bin/python -m app.cli.main migrate || rc=$?
    db_run -e "PF_AUTH_TEST_DB=$authdb" -e PYTHONPATH=/work/backend -w /work "$image" \
      /work/.cache/ci/venv/bin/python -m pytest -c tests/pytest.ini --rootdir tests tests/auth || rc=$?
    # Phase 7 D5: chat, budget and streaming over HTTP; platform overhead with CI bounds (A1).
    db_run -e PF_DB_NAME="$chatdb" -w /work/backend "$image" \
      /work/.cache/ci/venv/bin/python -m app.cli.main migrate || rc=$?
    db_run -e "PF_CHAT_TEST_DB=$chatdb" -e PYTHONPATH=/work/backend:/work/tests/privacy \
      -w /work "$image" \
      /work/.cache/ci/venv/bin/python -m pytest -c tests/pytest.ini --rootdir tests tests/chat || rc=$?
    db_run -e "PF_CHAT_TEST_DB=$chatdb" -e "PF_BENCH_STRICT=${PF_BENCH_STRICT:-0}" \
      -e PYTHONPATH=/work/backend:/work/tests/chat -w /work "$image" \
      /work/.cache/ci/venv/bin/python tests/load/overhead_bench.py || rc=$?
    # Phase 10 D6: honeytoken canary with the production redactor.
    db_run -e "PF_CHAT_TEST_DB=$chatdb" -e PYTHONPATH=/work/backend:/work/tests/chat \
      -w /work "$image" /work/.cache/ci/venv/bin/python tests/privacy/nightly_canary.py || rc=$?
    # Phase 16 D4: the age program of the image, as export and import use it.
    docker run --rm --network none --read-only --tmpfs /tmp --cap-drop ALL \
      --label com.docker.compose.project= -e PYTHONPATH=/app \
      -v "$root/tests/net/age_image_check.py:/check.py:ro" \
      --entrypoint python pf-backend:local /check.py || rc=$?
    # Phase 15 D5: the maintenance container reaches the database and both chains.
    docker compose --profile maintenance run --rm --no-deps pfctl retention run --dry-run || rc=$?
    # Phase 10 D3: Squid tunnels against egress_audit.
    tests/net/reconcile_test.sh || rc=$?
    # Phase 15 D3: alerts from real events (G26).
    tests/net/alerts_test.sh || rc=$?
    # Phase 16 D6: the external digest of the audit chains (G38).
    tests/net/worm_test.sh || rc=$?
    psql_root -c "DROP DATABASE IF EXISTS $scratch" || true
    psql_root -c "DROP DATABASE IF EXISTS $crypto" || true
    psql_root -c "DROP DATABASE IF EXISTS $authdb" || true
    psql_root -c "DROP DATABASE IF EXISTS $chatdb" || true
    if [[ $rc -ne 0 ]]; then
      echo "FAIL: net db: schema, migrations, db, crypto, auth, chat, canary or reconciliation tests failed" >&2
      exit "$rc"
    fi
    echo "net db: PASS (V4, pfctl migrate + db-check, G32, tests/db, tests/crypto, tests/auth, tests/chat, A1, ADD-20, reconciliation)"
    ;;
  logs)
    rm -rf "$logs"
    mkdir -p "$logs"
    docker compose --profile core logs --no-color --no-log-prefix unbound >"$logs/unbound.log" 2>&1 || true
    docker compose --profile core logs --no-color --no-log-prefix egress-gateway >"$logs/egress-gateway.log" 2>&1 || true
    for f in access.log access.log.0 cache.log; do
      docker compose --profile core exec -T egress-gateway cat "/var/log/squid/$f" >"$logs/squid-$f" 2>/dev/null || true
    done
    if ! as_root scripts/scan_logs_for_secrets.sh "$logs" run/secrets; then
      rm -rf "$logs"
      echo "FAIL: logs contained secret material; removed, not uploaded" >&2
      exit 1
    fi
    ls -l "$logs"
    ;;
  down)
    if foreign_stack; then
      echo "FAIL: the 'pf' stack belongs to another checkout; not touching it" >&2
      exit 1
    fi
    if [[ -f "$marker" ]]; then
      docker compose --profile full --profile voice down --volumes --remove-orphans --timeout 20
      rm -f "$marker"
    else
      echo "down: no stack started by this checkout"
    fi
    if [[ $linux -eq 1 ]] && command -v nft >/dev/null 2>&1; then
      if as_root nft list table inet pf >/dev/null 2>&1; then
        as_root nft delete table inet pf
        echo "down: nft table inet pf removed"
      fi
    fi
    ;;
  *)
    echo "usage: $0 tools|lint|up|voice|nft|egress|smoke|observe|db|logs|down|local-only|restore-drill|chaos" >&2
    exit 2
    ;;
esac
