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
rows() {
  sql "INSERT INTO egress_audit (ts, provider, model_id, status)
       SELECT now(), 'openai', 'reconcile-test', 'ALLOWED' FROM generate_series(1, $1)" >/dev/null
}
expect() {
  local want="$1" text="$2" rc=0
  scripts/reconcile.sh || rc=$?
  if [[ $rc -ne $want ]]; then
    echo "FAIL: reconcile_test: $text => exit $rc, expected $want" >&2
    exit 1
  fi
  echo "PASS: reconcile_test: $text => exit $rc"
}

trap cleanup EXIT
cleanup
tunnels="$(docker compose --profile core exec -T egress-gateway cat /var/log/squid/access.log |
  awk '$3 == "backend" && $4 == "CONNECT" && $6 == "200"' | wc -l | tr -d ' ')"
rows "$tunnels"
expect 0 "$tunnels tunnels and as many rows"
rows 1
expect 1 "one row without a tunnel"
cleanup
if [[ "$tunnels" -gt 0 ]]; then
  expect 1 "$tunnels tunnels without a row"
fi
if sql "SET ROLE pf_readonly; DELETE FROM egress_audit" >/dev/null 2>&1; then
  echo "FAIL: reconcile_test: pf_readonly can delete" >&2
  exit 1
fi
echo "PASS: reconcile_test: pf_readonly cannot write"
