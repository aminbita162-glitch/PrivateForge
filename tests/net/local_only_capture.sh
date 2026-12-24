#!/usr/bin/env bash
# A3 (Phase 11 D5): LOCAL_ONLY emits nothing. Also CH-5 (D6): without the local model a
# LOCAL_ONLY request ends with a clear error and nothing is sent anywhere else.
#   1. capture + 20 LOCAL_ONLY scenarios through the real API       => 0 packets
#   2. same capture, the local model is killed, one more request    => 0 packets, clear error
#   3. positive control: one SENSITIVE message to the provider mock => packets MUST be seen
# The filter keeps packets of the project containers whose destination is not private.
# Excluded on purpose, because no project container takes part: the VPN and SSH management
# traffic of the host, and background traffic of the CI runner (docs/verify.md, A3).
# Uses a stack of its own (docker-compose.local-only.yml: stub model, provider mock on
# 203.0.113.0/24) and removes it at the end. Linux only: elsewhere it prints SKIP-DEV, and
# with --require-linux (CI) that is a failure.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

require_linux=0
if [[ "${1:-}" == --require-linux ]]; then
  require_linux=1
elif [[ $# -gt 0 ]]; then
  echo "usage: $0 [--require-linux]" >&2
  exit 2
fi
if [[ "$(uname -s)" != Linux ]]; then
  if [[ $require_linux -eq 1 ]]; then
    echo "FAIL: --require-linux given on a non-Linux host" >&2
    exit 1
  fi
  echo "SKIP-DEV(needs Linux host): LOCAL_ONLY capture (A3) not run on $(uname -s)"
  exit 0
fi

export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
state="$root/.cache/ci/local-only"
work="$(mktemp -d "${TMPDIR:-/tmp}/pf-capture.XXXXXX")"
private="dst net 10.0.0.0/8 or dst net 172.16.0.0/12 or dst net 192.168.0.0/16 or dst net 127.0.0.0/8"

compose() {
  docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.local-only.yml \
    --profile full "$@"
}
pfctl() {
  compose exec -T backend python -m app.cli.main "$@" </dev/null
}
driver() {
  compose exec -T backend python - "$1" <tests/net/local_only_scenarios.py
}
fail() {
  echo "FAIL: $*" >&2
  exit 1
}

capture_pid=""
cleanup() {
  local rc=$?
  if [[ -n "$capture_pid" ]]; then
    as_root kill -INT "$capture_pid" 2>/dev/null || true
  fi
  if [[ $rc -ne 0 ]]; then
    compose logs --no-color --tail 60 backend worker ollama openai-mock egress-gateway || true
  fi
  if [[ -f "$pf_marker" ]] && ! foreign_stack; then
    compose down --volumes --remove-orphans --timeout 20 || true
    rm -f "$pf_marker"
  fi
  as_root rm -rf "$work"
  rm -rf "$state"
  exit "$rc"
}
trap cleanup EXIT

# start_capture <name>: tcpdump on all interfaces, restricted to the project containers.
start_capture() {
  local name="$1" ids hosts="" ip deadline
  ids="$(compose ps -q)"
  # shellcheck disable=SC2086
  for ip in $(docker inspect --format \
    '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' $ids); do
    hosts="${hosts:+$hosts or }host $ip"
  done
  [[ -n "$hosts" ]] || fail "no container addresses"
  # shellcheck disable=SC2016
  as_root bash -c 'echo $$ >"$1.pid"; exec tcpdump -i any -nn -U -Z root -w "$1.pcap" "$2" 2>"$1.log"' \
    capture "$work/$name" "ip and ($hosts) and not ($private)" &
  deadline=$((SECONDS + 20))
  until grep -q 'listening on' "$work/$name.log" 2>/dev/null; do
    [[ $SECONDS -lt $deadline ]] || fail "tcpdump did not start: $(cat "$work/$name.log" 2>/dev/null)"
    sleep 0.2
  done
  capture_pid="$(cat "$work/$name.pid")"
}

# stop_capture <name>: sets `packets` to the number of captured packets.
stop_capture() {
  local name="$1"
  sleep 3
  as_root kill -INT "$capture_pid"
  wait || true
  capture_pid=""
  grep -Eq '^0 packets dropped by kernel' "$work/$name.log" \
    || fail "tcpdump lost packets: $(cat "$work/$name.log")"
  as_root tcpdump -nn -r "$work/$name.pcap" >"$work/$name.txt" 2>/dev/null
  packets="$(wc -l <"$work/$name.txt" | tr -d ' ')"
}

provider_requests() {
  compose logs --no-color --no-log-prefix openai-mock | awk '/^REQUEST / { n++ } END { print n + 0 }'
}

if ! command -v tcpdump >/dev/null 2>&1; then
  [[ "${CI:-}" == true ]] || fail "tcpdump is not installed"
  sudo -n apt-get update -qq
  sudo -n apt-get install -y -qq --no-install-recommends tcpdump
fi

claim_stack
render_run_files

# Throwaway certificate for api.openai.com and a synthetic key; both only for this stack.
rm -rf "$state"
mkdir -p "$state/ca" "$state/tls"
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 2 -subj "/CN=synthetic test CA" \
  -keyout "$work/ca.key" -out "$state/ca/ca.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=api.openai.com" \
  -keyout "$state/tls/server.key" -out "$work/server.csr" 2>/dev/null
printf 'subjectAltName = DNS:api.openai.com\nbasicConstraints = critical, CA:FALSE\n' >"$work/server.ext"
openssl x509 -req -in "$work/server.csr" -CA "$state/ca/ca.pem" -CAkey "$work/ca.key" \
  -CAcreateserial -days 2 -sha256 -extfile "$work/server.ext" -out "$state/tls/server.crt" 2>/dev/null
printf 'synthetic-%s\n' "$(openssl rand -hex 12)" >"$state/openai_api_key"
chmod 0755 "$state" "$state/ca" "$state/tls"
chmod 0444 "$state/ca/ca.pem" "$state/tls/server.crt" "$state/tls/server.key" "$state/openai_api_key"

# The bind mount of the worker; the engine would create a missing directory as root.
mkdir -p .cache/models/embedding
build_images compose build backend worker egress-gateway unbound
compose up --detach --wait --wait-timeout 240 backend worker ollama openai-mock
pfctl migrate
pfctl init-keys
pfctl models set --profile Fast --model-id synthetic-model --api-flavor responses \
  --context-window 32000 --max-output-tokens 1024 --price-in 0.000001 --price-out 0.000001
pfctl models enable --profile Fast
pfctl models set --profile Local --model-id stub-vision:latest \
  --context-window 8192 --max-output-tokens 256
pfctl models enable --profile Local
pfctl models check
# The keys exist now: the restarted backend unlocks itself from the keyfile.
compose restart backend
compose up --detach --wait --wait-timeout 120 backend worker ollama openai-mock
# The start-up self-test probes 1.1.1.1 once; it must be over before the capture starts.
sleep 10

# E6 and E16 for the model server: it has the network position of the real one (net_llm only).
blocked() {
  local id="$1" out
  shift
  out="$(compose exec -T ollama python - "$@" <tests/net/probe.py)"
  case "$out" in
    *'"outcome": "BLOCKED"'* | *'"outcome": "UNRESOLVED"'*) echo "PASS $id ollama $* => blocked" ;;
    *) fail "$id ollama $*: ${out:-no result}" ;;
  esac
}
blocked E6 tcp 1.1.1.1 443
blocked E6 resolve example.com
blocked E16 resolve api.openai.com
blocked E16 tcp 9.9.9.9 853

start_capture local
driver local
compose kill ollama
driver absent
stop_capture local
if [[ "$packets" -ne 0 ]]; then
  sed -n '1,20p' "$work/local.txt" >&2
  fail "A3: $packets packets left during LOCAL_ONLY"
fi
[[ "$(provider_requests)" -eq 0 ]] || fail "CH-5: the provider mock was called"
echo "PASS A3: 0 packets to non-private addresses during 20 LOCAL_ONLY scenarios"
echo "PASS CH-5: local model killed, clear error, 0 packets, 0 provider requests"

start_capture control
driver control
stop_capture control
[[ "$packets" -gt 0 ]] || fail "positive control: the capture did not see the permitted send"
[[ "$(provider_requests)" -eq 1 ]] || fail "positive control: provider requests: $(provider_requests)"
echo "PASS control: the capture saw $packets packets of the permitted send"
