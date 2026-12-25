#!/usr/bin/env bash
# scripts/alerts.sh on the running stack (Phase 15 D3, G26): real events become alerts in the state
# file of the backend, in run/alerts.log and at the command of the owner; they end again; a
# backend that does not answer is an alert as well. The rules themselves are tested one by one in
# backend/tests/observability/test_alerts.py. Synthetic rows are removed again.
# Run by scripts/net.sh db.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-alerts.XXXXXX")"

sql() {
  docker compose --profile core exec -T postgres psql --no-psqlrc --quiet --tuples-only \
    --no-align -v ON_ERROR_STOP=1 --username postgres --dbname pf -c "$1"
}
cleanup() {
  sql "DELETE FROM egress_audit WHERE model_id IN ('alerts-test', 'alerts-base');
       DELETE FROM budget_state WHERE \"window\" = 'trip:honeytoken'" >/dev/null || true
  docker compose --profile core start backend >/dev/null 2>&1 || true
  rm -rf "$tmp"
  as_root rm -rf run/status run/alerts/state.json run/alerts.log
}
trap cleanup EXIT
fail() {
  echo "FAIL: alerts_test: $1" >&2
  cat "$tmp/out" >&2 || true
  exit 1
}
run() { # run <expected exit code>
  local rc=0
  PF_ALERT_CMD="$tmp/notify" as_root env "PF_ALERT_CMD=$tmp/notify" \
    "PF_VPN_BIND_IP=$PF_VPN_BIND_IP" scripts/alerts.sh >"$tmp/out" 2>&1 || rc=$?
  [[ $rc -eq $1 ]] || fail "exit $rc, expected $1"
}
active() { grep -q "^ALERT $1 " "$tmp/out"; }

# The command writes its arguments one per line; it must never see a shell expansion.
cat >"$tmp/notify" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$#" "\$@" >>"$tmp/calls"
EOF
chmod 0755 "$tmp" "$tmp/notify"
# scripts/alerts.sh runs as root on Linux and must not be the one that creates this file.
: >"$tmp/calls"
chmod 0666 "$tmp/calls"
as_root rm -rf run/alerts.log run/alerts/state.json
# Tunnels of earlier network tests have no row; these rows make the starting point equal.
tunnels="$(docker compose --profile core exec -T egress-gateway sh -c 'cat /var/log/squid/access.log*' |
  awk '$3 == "backend" && $4 == "CONNECT" && $6 == "200"' | wc -l | tr -d ' ')"
sql "INSERT INTO egress_audit (ts, provider, model_id, status)
     SELECT now() - interval '2 hours', 'openai', 'alerts-base', 'ALLOWED' FROM generate_series(1, $tunnels)" >/dev/null

run 0
for code in RECONCILIATION_MISMATCH CIRCUIT_OPEN HONEYTOKEN_FAILED BACKUP_FAILED; do
  if active "$code"; then fail "$code before anything happened"; fi
done
[[ "$(docker compose --profile core exec -T backend python -c \
  "from pathlib import Path; from app.services.observability.facts import load_state; print(load_state(Path('/run/pf-alerts/state.json')) is not None)")" == True ]] ||
  fail "the backend cannot read the state"
echo "PASS: alerts_test: a quiet stack, and the backend reads the result"

# A send without a tunnel, an open circuit, refused requests and a failed backup.
sql "INSERT INTO egress_audit (ts, provider, model_id, status)
     SELECT now() - interval '2 hours', 'openai', 'alerts-test', 'ALLOWED' FROM generate_series(1, 500);
     INSERT INTO budget_state (\"window\", window_start) VALUES ('trip:honeytoken', now())" >/dev/null
docker compose --profile core exec -T backend python - <<'PY'
import socket

for _ in range(12):
    with socket.create_connection(("egress-gateway", 3128), timeout=5) as gateway:
        gateway.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
        gateway.recv(64)
PY
mkdir -p run/status 2>/dev/null || as_root mkdir -p run/status
as_root sh -c "echo '{\"ok\": false, \"at\": \"2026-01-01T00:00:00Z\"}' >run/status/backup.json"
: >"$tmp/calls"
run 0
for code in RECONCILIATION_MISMATCH CIRCUIT_OPEN HONEYTOKEN_FAILED EGRESS_DENIED BACKUP_FAILED; do
  active "$code" || fail "$code is missing"
  as_root grep -q " RAISED $code critical " run/alerts.log || fail "$code is not in run/alerts.log"
done
for code in RECONCILIATION_MISMATCH CIRCUIT_OPEN HONEYTOKEN_FAILED BACKUP_FAILED; do
  [[ "$(grep -c "^$code\$" "$tmp/calls")" == 1 ]] || fail "the command was not told about $code once"
done
if grep -Evq '^(3|[A-Z_0-9]+|critical|warning|[A-Za-z0-9 ,;:%>-]+)$' "$tmp/calls"; then fail "unexpected arguments"; fi
echo "PASS: alerts_test: five planted events are alerts in all places"

calls="$(wc -l <"$tmp/calls")"
run 0
active CIRCUIT_OPEN || fail "a lasting alert went away"
[[ "$(wc -l <"$tmp/calls")" == "$calls" ]] || fail "the command was told twice"
echo "PASS: alerts_test: a lasting alert is reported once"

sql "DELETE FROM egress_audit WHERE model_id = 'alerts-test';
     DELETE FROM budget_state WHERE \"window\" = 'trip:honeytoken'" >/dev/null
as_root sh -c "echo damaged >run/alerts/state.json"
run 0
if active CIRCUIT_OPEN || active RECONCILIATION_MISMATCH; then fail "an alert did not end"; fi
echo "PASS: alerts_test: alerts end, and a damaged state file does not stop the check"

docker compose --profile core stop --timeout 10 backend >/dev/null 2>&1
run 1
active SOURCE_UNAVAILABLE || fail "a stopped backend is no alert"
docker compose --profile core up --detach --wait --no-deps backend >/dev/null 2>&1
run 0
as_root grep -q "RAISED SOURCE_UNAVAILABLE critical the backend or its database does not answer" run/alerts.log ||
  fail "the stopped backend is not in run/alerts.log"
echo "PASS: alerts_test: a backend that does not answer is an alert"
