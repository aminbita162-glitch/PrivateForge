#!/usr/bin/env bash
# Reconciliation of external sends (Phase 10 D3, DEV-13, E15): Squid CONNECT tunnels of the
# backend against the ALLOWED rows of egress_audit. The backend never sees Squid logs, so this
# is a maintenance job on the host: the log volume is mounted read-only into a container
# without network, and the count is read as pf_readonly in a read-only transaction.
# Every attempt of a send opens one tunnel and writes one row; a tunnel without a row is
# traffic nobody recorded. scripts/alerts.sh runs it (docs/operations.md).
#
# Bounds: Squid logs a tunnel when it closes, a row is written before it opens. So both sides are
# counted between two moments at which no send was open, that is after PF_RECONCILE_QUIET_S
# seconds (default 900, longer than the longest wait for a provider) without a new row. The first
# one lies 28 days back, less than the kept logs (30 days) and rows (90 days); the last one is
# now, or the start of the sends that still go on.
# It also prints how many requests the gateway refused in the last hour (app/.../alerts.py).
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
    --no-align -v ON_ERROR_STOP=1 --username postgres --dbname pf "$@"
}
quiet="${PF_RECONCILE_QUIET_S:-900}"
if [[ ! "$quiet" =~ ^[0-9]{1,5}$ ]]; then
  echo "RECONCILE ERROR PF_RECONCILE_QUIET_S must be a number of seconds" >&2
  exit 2
fi

# Databases created before Phase 10 have no pf_readonly yet (infra/postgres/init.sql).
if ! psql_root >/dev/null <<'SQL'; then
SELECT 'CREATE ROLE pf_readonly NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pf_readonly') \gexec
GRANT SELECT ON egress_audit TO pf_readonly;
SQL
  echo "RECONCILE ERROR the database role pf_readonly could not be prepared" >&2
  exit 2
fi

if ! found="$(psql_root -v "quiet=$quiet seconds" --field-separator ' ' <<'SQL'
BEGIN READ ONLY;
SET LOCAL ROLE pf_readonly;
WITH edge AS (SELECT now() - interval '28 days' AS oldest, interval :'quiet' AS quiet),
sends AS (
  SELECT ts, ts - lag(ts) OVER (ORDER BY ts) AS before, lead(ts) OVER (ORDER BY ts) - ts AS after
  FROM egress_audit, edge
  WHERE provider = 'openai' AND status = 'ALLOWED' AND ts >= oldest - quiet
),
bounds AS (
  SELECT
    CASE WHEN EXISTS (SELECT FROM sends WHERE ts < oldest)
      THEN (SELECT min(ts) + quiet FROM sends WHERE after IS NULL OR after >= quiet)
      ELSE oldest END AS since,
    CASE WHEN EXISTS (SELECT FROM sends WHERE ts > now() - quiet)
      THEN (SELECT max(ts) FROM sends WHERE before IS NULL OR before >= quiet)
      ELSE now() + interval '1 second' END AS until
  FROM edge
)
SELECT round(extract(epoch FROM since), 3), round(extract(epoch FROM until), 3),
  (SELECT count(*) FROM sends WHERE ts >= since AND ts < until)
FROM bounds;
COMMIT;
SQL
)" || [[ ! "$found" =~ ^[0-9.]+\ [0-9.]+\ [0-9]+$ ]]; then
  echo "RECONCILE ERROR egress_audit could not be counted" >&2
  exit 2
fi
read -r since until count <<<"$found"

rc=0
docker run --rm --network none --user 13:13 --read-only --cap-drop ALL \
  -v pf_squid_logs:/logs:ro -v "$root/tests/net:/t:ro" "$(pf_image python)" \
  python /t/reconcile.py --squid-log /logs --audit-success-count "$count" \
  --since "$since" --until "$until" --denied-since "$(($(date +%s) - 3600))" || rc=$?
if [[ $rc -eq 1 ]]; then
  echo "ALERT reconciliation mismatch: tunnels and egress_audit differ, see rb-07 section 5" >&2
fi
exit "$rc"
