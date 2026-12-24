#!/usr/bin/env bash
# Canary scan (Phase 5 D5, gates G03/A4 [D]): nothing readable leaves the
# service layer. Synthetic canary strings are inserted through the crypto
# layer into messages, titles, memory, settings, projects and documents, then the raw database
# (pg_dump plain format inside the postgres container), the collected service
# logs and the pg_data volume are searched for every canary in UTF-8, UTF-16
# and base64 form. PASS = zero hits. Canaries are generated at runtime and
# never printed (R-013).
# Usage: scripts/canary_scan.sh   (the CORE stack must be up: scripts/net.sh up)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

marker="$root/.cache/ci/net-owned"
scratch="$root/.cache/ci/canary"
tokens="/work/.cache/ci/canary/tokens.json"
image="$(pf_image python)"

if [[ ! -f "$marker" ]]; then
  echo "FAIL: canary scan: the stack is not up (scripts/net.sh up)" >&2
  exit 1
fi
mkdir -p "$scratch"

db_env=(
  -e PF_DB_HOST=postgres -e PF_DB_PORT=5432 -e PF_DB_NAME=pf -e PF_DB_USER=pf_app
  -e PF_DB_PASSWORD_FILE=/work/run/secrets/db_password
  -e PF_DB_CA_FILE=/work/run/certs/ca.pem
  -e PF_KEK_KEYFILE=/work/run/secrets/kek_keyfile
)
db_run() {
  docker run --rm --network pf_net_data --user "$(id -u):$(id -g)" --group-add 10100 \
    -e HOME=/tmp -e LC_ALL=C.UTF-8 -e TZ=UTC -e PYTHONDONTWRITEBYTECODE=1 \
    "${db_env[@]}" -v "$root:/work" "$@"
}

# 1) Insert canary strings through the service layer (initializes keys once).
db_run -e PYTHONPATH=/work/backend -w /work "$image" \
  /work/.cache/ci/venv/bin/python /work/tests/crypto/canary_run.py insert \
  --tokens "$tokens"

# 2) Raw database as pg_dump plain format, produced inside the container.
docker compose --profile core exec -T postgres \
  pg_dump --username postgres --no-owner --no-privileges --dbname pf >"$scratch/dump.sql"

# 3) Service logs (backend and worker; no other service stores content).
docker compose --profile core logs --no-color --no-log-prefix backend worker \
  >"$scratch/services.log" 2>&1 || true

# 4) Scan the dump, the logs and the raw pg_data volume (read-only mount).
#    Root is required: PGDATA is mode 0700 owned by uid 999, so any other user
#    would silently scan zero volume files (a false PASS).
docker run --rm --network none --user 0:0 \
  -e HOME=/tmp -e LC_ALL=C.UTF-8 -e TZ=UTC -e PYTHONDONTWRITEBYTECODE=1 \
  -e PYTHONPATH=/work/backend \
  -v "$root:/work" -v pf_pg_data:/pgdata:ro -w /work "$image" \
  /work/.cache/ci/venv/bin/python /work/tests/crypto/canary_run.py scan \
  --tokens "$tokens" \
  /work/.cache/ci/canary/dump.sql /work/.cache/ci/canary/services.log /pgdata

# 5) Remove the inserted rows so repeated runs stay clean.
db_run -e PYTHONPATH=/work/backend -w /work "$image" \
  /work/.cache/ci/venv/bin/python /work/tests/crypto/canary_run.py clean \
  --tokens "$tokens"

echo "canary scan: PASS (G03/A4: dump, logs and pg_data contain no canary)"
