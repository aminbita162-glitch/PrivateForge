#!/usr/bin/env bash
# scripts/reconcile.sh on the running stack: equal counts pass, one unrecorded or one surplus
# send is an alert, and pf_readonly cannot write. Synthetic rows are removed again.
# Run by scripts/net.sh db (egress_audit exists only after the migrations).
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"

sql() {
  docker compose --profile core exec -T postgres psql --no-psqlrc --quiet --tuples-only \
    --no-align -v ON_ERROR_STOP=1 --username postgres --dbname pf -c "$1"
}
cleanup() {
  sql "DELETE FROM egress_audit WHERE model_id = 'reconcile-test'" >/dev/null
}
rows() { # rows <count> [<age>]
  sql "INSERT INTO egress_audit (ts, provider, model_id, status)
       SELECT now() - interval '${2:-0 seconds}', 'openai', 'reconcile-test', 'ALLOWED' FROM generate_series(1, $1)" >/dev/null
}
expect() {
  local want="$1" text="$2" rc=0 # expect <exit code> <text> [<quiet seconds>]
  PF_RECONCILE_QUIET_S="${3:-0}" scripts/reconcile.sh || rc=$?
  if [[ $rc -ne $want ]]; then
    echo "FAIL: reconcile_test: $text => exit $rc, expected $want" >&2
    exit 1
  fi
  echo "PASS: reconcile_test: $text => exit $rc"
}

trap cleanup EXIT
cleanup
tunnels="$(docker compose --profile core exec -T egress-gateway sh -c 'cat /var/log/squid/access.log*' |
  awk '$3 == "backend" && $4 == "CONNECT" && $6 == "200"' | wc -l | tr -d ' ')"
rows "$tunnels"
expect 0 "$tunnels tunnels and as many rows"
rows 1
expect 1 "one row without a tunnel"
cleanup
# With the normal bounds a send that may still be open is left for later, an old one is not.
rows 1
rows "$((tunnels + 1))" "2 hours"
expect 1 "an old row without a tunnel beside a new one" 900
sql "DELETE FROM egress_audit WHERE model_id = 'reconcile-test' AND ts < now() - interval '60 seconds'" >/dev/null
if [[ "$tunnels" -eq 0 ]]; then
  expect 0 "one row that is only seconds old" 900
fi
rows 1 "40 days"
if [[ "$tunnels" -eq 0 ]]; then
  expect 0 "a row that is older than the log" 900
fi
cleanup
if [[ "$tunnels" -gt 0 ]]; then
  expect 1 "$tunnels tunnels without a row"
fi
if sql "SET ROLE pf_readonly; DELETE FROM egress_audit" >/dev/null 2>&1; then
  echo "FAIL: reconcile_test: pf_readonly can delete" >&2
  exit 1
fi
echo "PASS: reconcile_test: pf_readonly cannot write"

# Phase 15 D1: rotation keeps every line where the reconciliation finds it, and runs once a day.
rows "$tunnels"
scripts/rotate_logs.sh
expect 0 "$tunnels tunnels after the rotation"
if [[ "$(scripts/rotate_logs.sh)" != *"nothing to do"* ]]; then
  echo "FAIL: reconcile_test: a second rotation on the same day" >&2
  exit 1
fi
echo "PASS: reconcile_test: one rotation a day"
