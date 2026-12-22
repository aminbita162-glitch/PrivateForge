#!/usr/bin/env bash
# CI job "net" steps (Phase 3 D6), identical locally (scripts/ci_local.sh) and in CI.
# Usage: scripts/net.sh tools|lint|up|nft|egress|smoke|db|logs|down
#   tools   host tools present (CI runner: missing htpasswd/nft are installed with apt)
#   lint    docker compose config (hermetic env), negative control, policy tests
#   up      secrets/certs (via sudo on Linux when needed) then scripts/up.sh
#   nft     Linux: render infra/nft/pf.nft and load it (sudo nft); other hosts: SKIP-DEV
#   egress  tests/net/egress_test.sh (with --require-linux on Linux)
#   smoke   tests/net/smoke_test.sh
#   db      V4 secret files, pfctl migrate + db-check, tests/db, tests/crypto and
#           tests/auth, tests/chat and the overhead benchmark against the compose postgres (G32); scratch databases are
#           created for the migration cycle and the crypto, auth and chat suites
#   logs    collect squid/unbound logs into .cache/ci/net-logs; kept only if secret-free
#   down    docker compose down -v (only a stack this checkout started) and nft cleanup
# Safety: a "pf" stack, or "pf" volumes, from another checkout are never touched.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
marker="$root/.cache/ci/net-owned"
config="$root/.cache/ci/compose-config.json"
logs="$root/.cache/ci/net-logs"
linux=0
[[ "$(uname -s)" == Linux ]] && linux=1

as_root() {
  if [[ $linux -eq 1 && "$(id -u)" -ne 0 ]]; then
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
    pf_container python none . env PF_COMPOSE_CONFIG=/work/.cache/ci/compose-config.json \
      "PF_COMPOSE_HOST_ROOT=$root" PYTHONPATH=/work/backend /work/.cache/ci/venv/bin/python -m pytest \
      -c tests/pytest.ini --rootdir tests tests/infra tests/net tests/contract
    ;;
  up)
    if foreign_stack; then
      echo "FAIL: a 'pf' compose stack from another checkout exists; not touching it" >&2
      exit 1
    fi
    if [[ ! -f "$marker" && -n "$(docker volume ls -q --filter label=com.docker.compose.project=pf)" ]]; then
      echo "FAIL: 'pf' volumes exist that this checkout did not create; not touching them" >&2
      exit 1
    fi
    mkdir -p "$root/.cache/ci"
    : >"$marker"
    if [[ ! -e run/secrets/db_password ]]; then
      as_root scripts/render_secrets.sh
    fi
    if [[ ! -e run/certs/ca.pem ]]; then
      as_root scripts/gen_certs.sh
    fi
    scripts/up.sh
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
      tests/net/egress_test.sh --require-linux
    else
      tests/net/egress_test.sh
    fi
    ;;
  smoke)
    tests/net/smoke_test.sh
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
    )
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
    db_run -e "PF_CHAT_TEST_DB=$chatdb" -e PYTHONPATH=/work/backend -w /work "$image" \
      /work/.cache/ci/venv/bin/python -m pytest -c tests/pytest.ini --rootdir tests tests/chat || rc=$?
    db_run -e "PF_CHAT_TEST_DB=$chatdb" -e "PF_BENCH_STRICT=${PF_BENCH_STRICT:-0}" \
      -e PYTHONPATH=/work/backend:/work/tests/chat -w /work "$image" \
      /work/.cache/ci/venv/bin/python tests/load/overhead_bench.py || rc=$?
    psql_root -c "DROP DATABASE IF EXISTS $scratch" || true
    psql_root -c "DROP DATABASE IF EXISTS $crypto" || true
    psql_root -c "DROP DATABASE IF EXISTS $authdb" || true
    psql_root -c "DROP DATABASE IF EXISTS $chatdb" || true
    if [[ $rc -ne 0 ]]; then
      echo "FAIL: net db: schema, migrations, db, crypto, auth or chat tests failed" >&2
      exit "$rc"
    fi
    echo "net db: PASS (V4, pfctl migrate + db-check, G32, tests/db, tests/crypto, tests/auth, tests/chat, A1)"
    ;;
  logs)
    rm -rf "$logs"
    mkdir -p "$logs"
    docker compose --profile core logs --no-color --no-log-prefix unbound >"$logs/unbound.log" 2>&1 || true
    docker compose --profile core logs --no-color --no-log-prefix egress-gateway >"$logs/egress-gateway.log" 2>&1 || true
    for f in access.log cache.log; do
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
      docker compose --profile core down --volumes --remove-orphans --timeout 20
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
    echo "usage: $0 tools|lint|up|nft|egress|smoke|db|logs|down" >&2
    exit 2
    ;;
esac
