#!/usr/bin/env bash
# Brings the logs of the containers to Loki (Phase 15 D2, FULL profile). No container may read the
# socket of the engine, so the host does it: every line on stdout since the last run, one stream per
# service. Lines that arrive twice are stored once, because Loki compares time and text.
# Run it every five minutes from the scheduler of the host (docs/operations.md section 5).
# Usage: scripts/ship_logs.sh   (Loki must be up)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# The first run, or one after a long break, goes back one day.
since="$(($(date +%s) - 86400))"
mark="$root/run/ship_logs.since"
started="$(date +%s)"
if [[ -f "$mark" ]]; then
  last="$(<"$mark")"
  if [[ "$last" =~ ^[0-9]{10}$ && "$last" -gt "$since" ]]; then since="$last"; fi
fi

if [[ -z "$(docker ps --quiet --filter label=com.docker.compose.project=pf --filter label=com.docker.compose.service=loki)" ]]; then
  echo "FAIL: ship_logs: loki is not running (docs/operations.md section 5)" >&2
  exit 1
fi
image="$(pf_image python)"
rc=0
while read -r id service; do
  # The three services of this feature would only report about each other.
  case "$service" in prometheus | loki | grafana | "") continue ;; esac
  docker logs --timestamps --since "$since" "$id" 2>&1 |
    docker run --rm --interactive --network pf_net_observe --user 65534:65534 --read-only \
      --cap-drop ALL --security-opt no-new-privileges -e PYTHONDONTWRITEBYTECODE=1 \
      -v "$root/infra/observability/push_logs.py:/push_logs.py:ro" "$image" \
      python /push_logs.py http://loki:3100 "$service" || rc=1
done < <(docker ps --all --filter label=com.docker.compose.project=pf \
  --format '{{.ID}} {{.Label "com.docker.compose.service"}}')
if [[ $rc -ne 0 ]]; then
  echo "FAIL: ship_logs: not every log was stored; the next run tries again" >&2
  exit 1
fi
mkdir -p "$root/run"
echo "$started" >"$mark"
