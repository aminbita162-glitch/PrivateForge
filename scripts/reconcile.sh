#!/usr/bin/env bash
# Reconciliation of external sends (Phase 10 D3, DEV-13, E15): Squid CONNECT tunnels of the
# backend against the ALLOWED rows of egress_audit. The backend never sees Squid logs, so this
# is a maintenance job on the host: the log volume is mounted read-only into a container
# without network, and the count is read as pf_readonly in a read-only transaction.
# Every attempt of a send opens one tunnel and writes one row; a tunnel without a row is
# traffic nobody recorded. Schedule: hourly (docs/runbooks/rb-07-egress-maintenance.md).
# Exit: 0 equal, 1 mismatch (ALERT line on stderr), 2 not measurable.
# Usage: scripts/reconcile.sh   (the CORE stack must be up)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"

psql_root() {
  docker compose --profile core exec -T postgres psql --no-psqlrc --quiet --tuples-only \
    --no-align -v ON_ERROR_STOP=1 --username postgres --dbname pf
}

# Databases created before Phase 10 have no pf_readonly yet (infra/postgres/init.sql).
if ! psql_root >/dev/null <<'SQL'; then
SELECT 'CREATE ROLE pf_readonly NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pf_readonly') \gexec
GRANT SELECT ON egress_audit TO pf_readonly;
SQL
  echo "RECONCILE ERROR the database role pf_readonly could not be prepared" >&2
  exit 2
fi

if ! count="$(psql_root <<'SQL'
BEGIN READ ONLY;
SET LOCAL ROLE pf_readonly;
SELECT count(*) FROM egress_audit WHERE provider = 'openai' AND status = 'ALLOWED';
COMMIT;
SQL
)" || [[ ! "$count" =~ ^[0-9]+$ ]]; then
  echo "RECONCILE ERROR egress_audit could not be counted" >&2
  exit 2
fi

rc=0
docker run --rm --network none --user 13:13 --read-only --cap-drop ALL \
  -v pf_squid_logs:/logs:ro -v "$root/tests/net:/t:ro" "$(pf_image python)" \
  python /t/reconcile.py --squid-log /logs/access.log --audit-success-count "$count" || rc=$?
if [[ $rc -eq 1 ]]; then
  echo "ALERT reconciliation mismatch: tunnels and egress_audit differ, see rb-07 section 5" >&2
fi
exit "$rc"
