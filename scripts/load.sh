#!/usr/bin/env bash
# Load and soak test (Phase 17 D3, G29): 20 answers of 500 tokens at a time from the mock provider
# against the application on the postgres of the running stack. Bounds: errors <= 0.1 %, backend
# below 1.5 GB, no growth of memory, open files or tasks, and the overhead (time to the first
# byte of an answer) at the 95th percentile.
#   ci       2 minutes, overhead <= 1500 ms: finds gross faults only, because shared runners are slow
#            and 20 answers are five times what the product allows (KG-053, CI job "net")
#   release  15 minutes, overhead <= 150 ms
#   soak     PF_SOAK_MINUTES (default 360), overhead <= 150 ms
# Usage: scripts/load.sh ci|release|soak   (needs scripts/net.sh up and scripts/backend.sh install)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

case "${1:-}" in
  ci) duration=120s p95=1500 ;;
  release) duration=15m p95=150 ;;
  soak) duration="${PF_SOAK_MINUTES:-360}m" p95=150 ;;
  *)
    echo "usage: $0 ci|release|soak" >&2
    exit 2
    ;;
esac
if [[ ! "$duration" =~ ^[0-9]{1,4}[sm]$ ]]; then
  echo "load: PF_SOAK_MINUTES must be a number of minutes" >&2
  exit 2
fi
if [[ ! -f "$pf_marker" ]]; then
  echo "FAIL: load: the stack is not up (scripts/net.sh up)" >&2
  exit 1
fi
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
state="$root/.cache/ci/load"
name=pf-load-target
database=pf_load_test

psql_root() {
  docker compose --profile core exec -T postgres psql --no-psqlrc --quiet \
    --username postgres --dbname postgres "$@"
}
in_python() { # in_python <docker arguments> -- <command>: the environment of tests/chat
  local options=()
  while [[ "$1" != -- ]]; do
    options+=("$1")
    shift
  done
  shift
  docker run --network pf_net_data --user "$(id -u):$(id -g)" --group-add 10100 \
    -e HOME=/tmp -e LC_ALL=C.UTF-8 -e TZ=UTC -e PYTHONDONTWRITEBYTECODE=1 \
    -e PYTHONPATH=/work/backend:/work/tests/chat -e "PF_CHAT_TEST_DB=$database" \
    -e "PF_DB_NAME=$database" -e PF_DB_HOST=postgres -e PF_DB_USER=pf_app \
    -e PF_DB_PASSWORD_FILE=/work/run/secrets/db_password -e PF_DB_CA_FILE=/work/run/certs/ca.pem \
    -e PF_REDACTOR_MODEL=/work/.cache/models/en_core_web_md -v "$root:/work" -w /work/backend \
    "${options[@]}" "$(pf_image python)" /work/.cache/ci/venv/bin/python "$@"
}
cleanup() {
  local rc=$?
  if [[ $rc -ne 0 ]]; then docker logs --tail 40 "$name" 2>&1 || true; fi
  docker rm --force "$name" >/dev/null 2>&1 || true
  psql_root -c "DROP DATABASE IF EXISTS $database WITH (FORCE)" >/dev/null || true
  exit "$rc"
}
trap cleanup EXIT

scripts/fetch_models.sh en_core_web_md
rm -rf "$state"
mkdir -p "$state"
psql_root -c "DROP DATABASE IF EXISTS $database" -c "CREATE DATABASE $database OWNER pf_owner"
in_python --rm -- -m app.cli.main migrate
# The limits of the service "backend".
in_python --detach --name "$name" --memory 1536m --cpus 2 \
  -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 -- \
  /work/tests/load/target.py /work/.cache/ci/load >/dev/null
for _ in {1..120}; do
  if [[ -f "$state/target.json" ]]; then break; fi
  if [[ "$(docker inspect --format '{{.State.Running}}' "$name")" != true ]]; then break; fi
  sleep 1
done
if [[ ! -f "$state/target.json" ]]; then
  echo "FAIL: load: the target did not start" >&2
  exit 1
fi
rc=0
docker run --rm --network "container:$name" --user "$(id -u):$(id -g)" --read-only --tmpfs /tmp \
  --cap-drop ALL -e HOME=/tmp -e "PF_LOAD_DURATION=$duration" -e "PF_LOAD_P95_MS=$p95" \
  -v "$root/tests/load/streams.js:/streams.js:ro" -v "$state:/state" "$(pf_image k6)" \
  run --quiet --no-usage-report /streams.js || rc=$?
# 99: a threshold was missed; the evaluation names it.
if [[ $rc -ne 0 && $rc -ne 99 ]]; then
  echo "FAIL: load: k6 ended with $rc" >&2
  exit 1
fi
touch "$state/stop"
docker run --rm --network none --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$root/tests/load/evaluate.py:/evaluate.py:ro" -v "$state:/state:ro" "$(pf_image python)" \
  python /evaluate.py /state
