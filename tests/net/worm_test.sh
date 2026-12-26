#!/usr/bin/env bash
# scripts/worm_digest.sh on the running stack (Phase 16 D6, G38): the file only grows, and a row
# that disappears from the end of the audit log shows. On a host without append-only files only
# the skip is checked; the comparison itself has its tests in tests/chat/test_heads_sql.py.
# Run by scripts/net.sh db.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"

fail() {
  echo "FAIL: worm_test: $1" >&2
  exit 1
}
if [[ "$(uname -s)" != Linux ]]; then
  grep -q '^SKIP-DEV' < <(scripts/worm_digest.sh) || fail "no loud skip on $(uname -s)"
  echo "SKIP-DEV(needs Linux host): worm_test"
  exit 0
fi

dir=/var/lib/pf-worm-test
file="$dir/heads.log"
sql() {
  docker compose --profile core exec -T postgres psql --no-psqlrc --quiet --tuples-only \
    --no-align -v ON_ERROR_STOP=1 --username postgres --dbname pf -c "$1"
}
cleanup() {
  as_root chattr -a "$file" 2>/dev/null || true
  as_root rm -rf "$dir"
  sql "DROP TABLE IF EXISTS worm_test_row" >/dev/null 2>&1 || true
}
trap cleanup EXIT
digest() {
  as_root env "PF_WORM_DIR=$dir" "PF_VPN_BIND_IP=$PF_VPN_BIND_IP" scripts/worm_digest.sh "$@"
}
event() {
  docker compose --profile core exec -T backend python - <<'PY'
import asyncio
from app.core.clock import SystemClock
from app.core.config import Settings
from app.db.auditlog import SqlAuditLog
from app.db.engine import create_db_engine
from app.services.audit import Action, AuditEvent


async def main() -> None:
    engine = create_db_engine(Settings())
    await SqlAuditLog(engine, SystemClock()).append(AuditEvent(Action.POLICY_CHANGE, target="worm-test"))
    await engine.dispose()


asyncio.run(main())
PY
}

event >/dev/null 2>&1 || fail "no audit event could be written"
digest || fail "first line"
event >/dev/null 2>&1
digest || fail "second line"
[[ "$(as_root wc -l "$file" | awk '{ print $1 }')" == 2 ]] || fail "not two lines"
refused() { # refused <command>: the attribute stops even root
  if as_root "$@" "$file" 2>/dev/null; then fail "root could change the file: $1"; fi
}
refused truncate -s 0
refused sed -i 1d
refused rm -f
[[ "$(as_root wc -l "$file" | awk '{ print $1 }')" == 2 ]] || fail "the file changed"
echo "PASS: worm_test: the file only grows"

digest verify || fail "an intact database"
sql "CREATE TABLE worm_test_row AS SELECT * FROM audit_log ORDER BY id DESC LIMIT 1;
     DELETE FROM audit_log WHERE id = (SELECT id FROM worm_test_row)"
report="$(digest verify)" && fail "a missing row was not seen"
grep -q 'external digest FAILED: audit_log row' <<<"$report" || fail "wrong reason: $report"
sql "INSERT INTO audit_log SELECT * FROM worm_test_row"
digest verify >/dev/null || fail "the row is back"
echo "PASS: worm_test: a row missing at the end of the audit log shows"

as_root chattr -a "$file"
if digest >/dev/null 2>&1; then fail "a file without the attribute was accepted"; fi
if digest verify >/dev/null 2>&1; then fail "a file without the attribute was trusted"; fi
echo "PASS: worm_test: losing the attribute is an error"
