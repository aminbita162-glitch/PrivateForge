#!/usr/bin/env bash
# Prometheus, Loki and Grafana beside the running CORE stack (Phase 15 D2): the numbers of the
# backend and the logs of the containers arrive, Grafana reads both, nobody can log in, and none of
# the three has a way out. All questions come from a pinned python container on net_observe.
# Usage: tests/net/observe_test.sh   (scripts/net.sh observe starts the services first)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
image="$(pf_image python)"

as_root rm -f run/ship_logs.since
as_root scripts/ship_logs.sh
# The same lines once more: Loki must not store them twice.
as_root rm -f run/ship_logs.since
as_root scripts/ship_logs.sh >/dev/null
docker run --rm --interactive --network pf_net_observe --user 65534:65534 --read-only --cap-drop ALL \
  --security-opt no-new-privileges "$image" python - <tests/net/observe_check.py

fails=0
for svc in prometheus loki grafana; do
  id="$(docker compose --profile full ps -q "$svc")"
  for probe in "resolve example.com" "resolve api.openai.com" "tcp 1.1.1.1 443" "tcp egress-gateway 3128"; do
    read -r -a arguments <<<"$probe"
    out="$(docker run --rm --interactive --network "container:$id" --user 65534:65534 --read-only \
      --cap-drop ALL --security-opt no-new-privileges "$image" python - "${arguments[@]}" \
      <tests/net/probe.py 2>/dev/null || true)"
    if [[ "$out" == *'"outcome": "BLOCKED"'* || "$out" == *'"outcome": "UNRESOLVED"'* ]]; then
      echo "PASS: observe_test: $svc $probe is blocked"
    else
      echo "FAIL: observe_test: $svc $probe => ${out:-no result}" >&2
      fails=1
    fi
  done
done
exit "$fails"
