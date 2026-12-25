#!/usr/bin/env bash
# Rotates the logs of the egress gateway (Phase 15 D1): access.log -> access.log.0 -> ... Squid
# keeps 30 parts (logfile_rotate in infra/egress/squid.conf). All other services log to stdout;
# the container engine rotates those (docs/operations.md section 2).
# A part younger than 20 hours is left alone, so calling this too often cannot push out logs
# that scripts/reconcile.sh still compares with egress_audit (28 days).
# Usage: scripts/rotate_logs.sh   (once a day; the CORE stack must be up)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"

gateway() {
  docker compose --profile core exec -T egress-gateway "$@"
}
parts() {
  gateway find /var/log/squid -maxdepth 1 -name 'access.log.*' | wc -l | tr -d ' '
}

recent="$(gateway find /var/log/squid -maxdepth 1 -name access.log.0 -newermt '20 hours ago')"
if [[ -n "$recent" ]]; then
  echo "rotate_logs: nothing to do, the last rotation is less than 20 hours old"
  exit 0
fi
gateway squid -k rotate
for attempt in $(seq 1 20); do
  if gateway test -e /var/log/squid/access.log.0 -a -e /var/log/squid/access.log; then
    echo "rotate_logs: rotated, $(parts) older parts kept"
    exit 0
  fi
  if [[ $attempt -lt 20 ]]; then sleep 0.5; fi
done
echo "FAIL: rotate_logs: squid did not rotate its log" >&2
exit 1
