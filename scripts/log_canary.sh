#!/usr/bin/env bash
# No log holds content, credentials or names of files (Phase 15 D1/D7, gate A6/G25). Run after the
# e2e suite with the stack still up: 15-log-canary.spec.ts sent unique values through every kind
# of input. Reads the output of every container and the log volume of Squid, and proves first that
# the logs cover the requests of that spec (tests/net/log_canary.py searches).
# Usage: scripts/log_canary.sh   (scripts/e2e.sh scan calls it)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"

values="$root/.cache/ci/e2e/log-canaries.json"
scratch="$root/.cache/ci/log-canary"
if [[ ! -s "$values" ]]; then
  echo "FAIL: log canary: the e2e suite left no values (scripts/e2e.sh test)" >&2
  exit 1
fi
rm -rf "$scratch"
mkdir -p "$scratch/logs"
trap 'rm -rf "$scratch"' EXIT

while read -r id name; do
  docker logs "$id" >"$scratch/logs/$name.log" 2>&1
done < <(docker ps --all --filter label=com.docker.compose.project=pf --format '{{.ID}} {{.Names}}')
docker compose --profile core exec -T egress-gateway sh -c 'cat /var/log/squid/*.log*' \
  >"$scratch/logs/squid-volume.log"

# The failed login, the refused field and the aborted answer of the spec must be there, or the scan proves nothing.
for line in '"route": "/api/v1/auth/login", "status": 401' '"route": "/api/v1/conversations", "status": 422'; do
  if ! grep -qF "$line" "$scratch/logs/pf-backend-1.log"; then
    echo "FAIL: log canary: the backend log lacks $line" >&2
    exit 1
  fi
done
if ! grep -qF 'aborting with incomplete response' "$scratch/logs/pf-caddy-1.log"; then
  echo "FAIL: log canary: the proxy log lacks the aborted answer" >&2
  exit 1
fi
docker run --rm --network none --user "$(id -u):$(id -g)" --read-only --cap-drop ALL \
  -e PYTHONDONTWRITEBYTECODE=1 -v "$root/tests/net/log_canary.py:/log_canary.py:ro" \
  -v "$values:/values.json:ro" -v "$scratch/logs:/logs:ro" "$(pf_image python)" \
  python /log_canary.py /values.json /logs
echo "log canary: PASS (A6/G25: no value of the suite is in a log)"
