#!/usr/bin/env bash
# Backup, escrow and restore drill with little data (Phase 16 D1 to D3, D8; G24 [D], G11; CI job
# "restore-drill"). Real postgres and restic; also the failures: wrong escrow, a typing error, a
# policy that nobody approved, a damaged repository. Everything is synthetic and removed at the end.
# Between them the real way of an export: age, purge of everything, import (D4).
# Usage: tests/net/restore_test.sh   (by scripts/net.sh restore-drill; no other "pf" stack may exist)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
work="$(mktemp -d "${TMPDIR:-/tmp}/pf-restore.XXXXXX")"
work="$(cd "$work" && pwd -P)"
export PF_BACKUP_DIR="$work/repository"

host() { # host <script> [arguments]: as the scheduler of the host runs it
  as_root env "PF_VPN_BIND_IP=$PF_VPN_BIND_IP" "PF_BACKUP_DIR=$PF_BACKUP_DIR" "$@"
}
compose() {
  docker compose --profile core --profile maintenance "$@"
}
pfctl() {
  compose run --rm -T --no-deps pfctl "$@" </dev/null 2>/dev/null
}
seed() {
  compose run --rm -T --no-deps -v "$root/tests/net/restore_seed.py:/seed.py:ro" -e PYTHONPATH=/app \
    --entrypoint python pfctl /seed.py "$1" </dev/null >/dev/null
}
status() { # status <job> <jq filter>
  as_root cat "run/status/$1.json" | jq -e "$2" >/dev/null
}
fail() {
  echo "FAIL: restore_test: $1" >&2
  exit 1
}
refuses() { # refuses <expected text> <command...>
  local want="$1" output
  shift
  if output="$("$@" 2>&1)"; then fail "accepted: $*"; fi
  grep -qF "$want" <<<"$output" || fail "wrong reason, wanted '$want': $output"
}
cleanup() {
  local rc=$?
  if [[ $rc -ne 0 ]]; then compose logs --no-color --tail 40 postgres backend || true; fi
  if [[ -f "$pf_marker" ]] && ! foreign_stack; then
    compose down --volumes --remove-orphans --timeout 20 || true
    rm -f "$pf_marker"
  fi
  as_root rm -rf "$work" run/status run/backup run/secrets/restic_password
  exit "$rc"
}
if [[ -e run/secrets/restic_password || -e run/backup ]]; then
  echo "FAIL: restore_test: this checkout has a real backup; not touching it" >&2
  exit 1
fi
claim_stack
trap cleanup EXIT
render_run_files
build_images docker compose --profile core build backend
compose up --detach --wait --wait-timeout 240 --no-deps postgres
pfctl migrate
# Files belong to the backend; its volume gets owner and mode from the image.
pfctl init-keys
seed first

# -- backup --------------------------------------------------------------------
host scripts/backup/init.sh
[[ -z "$(as_root find "$PF_BACKUP_DIR" -name '*cache*')" ]] || fail "restic left a cache"
host scripts/backup/backup.sh
status backup '.ok == true' || fail "no result of the backup"
seed later
host scripts/backup/wal.sh
host scripts/backup/init.sh >/dev/null
if as_root grep -rqaE 'plan 1|synthetic document|owner@example' "$PF_BACKUP_DIR"; then
  fail "readable text in the repository"
fi
echo "PASS: restore_test: backup and WAL"

# -- escrow --------------------------------------------------------------------
mkdir "$work/stick"
refuses "only on a terminal" host scripts/backup/escrow.sh show
refuses "not into the checkout" host scripts/backup/escrow.sh usb "$root/run"
host scripts/backup/escrow.sh usb "$work/stick"
escrow="$work/stick/privateforge-escrow.txt"
host scripts/backup/escrow.sh verify "$escrow"
as_root cat "$escrow" >"$work/typed"
# One digit of the password replaced, as when it is copied by hand.
awk '/^backup-password: / { c = substr($0, 18, 1); $0 = substr($0, 1, 17) (c == "0" ? "1" : "0") substr($0, 19) } { print }' \
  "$work/typed" >"$work/typo"
refuses "typing error" host scripts/backup/escrow.sh verify "$work/typo"
other() { # other <line name>: a well-formed escrow with another value
  local value rest password kek
  value="$(openssl rand -hex 32)"
  rest="$(sed "s/^$1: .*/$1: $value/" "$work/typed")"
  password="$(sed -n 's/^backup-password: //p' <<<"$rest" | tr -d ' ')"
  kek="$(sed -n 's/^kek: //p' <<<"$rest" | tr -d ' ')"
  grep -v '^check: ' <<<"$rest"
  echo "check: $(printf '%s:%s' "$password" "$kek" | openssl dgst -sha256 -r | cut -c1-8)"
}
other backup-password >"$work/wrong-password"
other kek >"$work/wrong-kek"
echo "PASS: restore_test: escrow written and verified"

# -- restore drill --------------------------------------------------------------
refuses "typing error" host scripts/restore_drill.sh --escrow "$work/typo"
refuses "does not open the repository" host scripts/restore_drill.sh --escrow "$work/wrong-password"
refuses "KEK from the escrow opens the keys" host scripts/restore_drill.sh --escrow "$work/wrong-kek"
status restore_drill '.ok == false' || fail "a failed drill is not reported"
echo "PASS: restore_test: a wrong escrow is a clear failure"
host scripts/restore_drill.sh --escrow "$escrow"
# 13 conversations with a title and two messages each: the last one was only in the WAL.
status restore_drill '.ok and .samples.conversations == 10 and .samples.messages == 20
  and .samples.files == 1 and .samples.index_entries == 39' || fail "the drill found other numbers"
[[ ! -e run/drill && -z "$(docker volume ls -q --filter label=com.docker.compose.project=pfdrill)" ]] ||
  fail "the drill left something behind"
refuses "needs an empty installation" host scripts/backup/restore.sh
echo "PASS: restore_test: restore drill"

# -- export, purge, import ---------------------------------------------------------
tool() { # tool <arguments>: pfctl with stdin and messages
  compose run --rm -T --no-deps -v "$work:/exchange:ro" pfctl "$@"
}
granted() { # granted <kind> <phrase> <params>: id of an authorized operation
  pfctl operations break-glass --kind "$1" --confirm "$2" --params "$3" | tail -n 1
}
compose run --rm -T --no-deps --entrypoint age-keygen pfctl </dev/null >"$work/identity" 2>/dev/null
recipient="$(sed -n 's/^# public key: //p' "$work/identity")"
operation="$(granted full_export "EXPORT EVERYTHING" "{\"recipient\":\"$recipient\"}")"
tool export --operation "$operation" --recipient "$recipient" </dev/null >"$work/export.age" 2>/dev/null
[[ "$(head -c 21 "$work/export.age")" == "age-encryption.org/v1" ]] || fail "the export is no age file"
chmod 0755 "$work"
operation="$(granted global_purge "PURGE EVERYTHING" "{}")"
pfctl operations execute --kind global_purge --id "$operation" >/dev/null
tool import --archive /exchange/export.age <"$work/identity" >"$work/import.out" 2>&1 || fail "import"
grep -qF 'added conversations=13, documents=1, files=1, messages=26; already there nothing' \
  "$work/import.out" || fail "the import found other numbers: $(cat "$work/import.out")"
pfctl restore-check | tail -n 1 | jq -e '.conversations == 10 and .index_entries == 39' >/dev/null ||
  fail "the imported content cannot be read"
echo "PASS: restore_test: export, global purge and import"

# -- policy and second copy ------------------------------------------------------
mkdir "$work/disk"
params="{\"keep_daily\":2,\"keep_weekly\":1,\"keep_monthly\":1,\"offsite\":\"$work/disk\"}"
change=(scripts/backup/policy.sh set --keep-daily 2 --keep-weekly 1 --keep-monthly 1 --offsite "$work/disk")
refuses "NOT_FOUND" host "${change[@]}" --operation 00000000-0000-0000-0000-000000000001
operation="$(pfctl operations break-glass --kind backup_policy --params "$params" \
  --confirm "CHANGE THE BACKUP POLICY" | tail -n 1)"
host "${change[@]}" --operation "$operation"
host scripts/backup/backup.sh
[[ -e "$work/disk/privateforge/config" ]] || fail "no second copy"
echo "PASS: restore_test: approved policy and second copy"
as_root sed -i.bak 's/"keep_daily": 2/"keep_daily": 1/' run/backup/policy.json
refuses "nobody approved this policy" host scripts/backup/backup.sh
status backup '.ok == false' || fail "a refused policy is not reported"
as_root mv run/backup/policy.json.bak run/backup/policy.json
echo "PASS: restore_test: a policy that nobody approved removes nothing"

# -- new backup password -----------------------------------------------------------
operation="$(pfctl operations break-glass --kind escrow_regeneration \
  --confirm "REGENERATE THE ESCROW" | tail -n 1)"
host scripts/backup/escrow.sh regenerate --operation "$operation"
refuses "not the current one" host scripts/backup/escrow.sh verify "$escrow"
refuses "OPERATION_STATE" host scripts/backup/escrow.sh regenerate --operation "$operation"
echo "PASS: restore_test: new escrow, the old one is void"

# -- new KEK (G11) -------------------------------------------------------------------
keys_unlocked() { # the running backend has opened the keys with the key file it was started with
  for _ in {1..30}; do
    if compose exec -T backend python -c 'import http.client, json
c = http.client.HTTPConnection("127.0.0.1", 8000, timeout=3)
c.request("GET", "/api/v1/health")
raise SystemExit(json.load(c.getresponse()) != {"status": "ok", "db": "ok", "keys": "unlocked"})' \
      </dev/null 2>/dev/null; then return 0; fi
    sleep 2
  done
  return 1
}
compose up --detach --wait --wait-timeout 240 --no-deps backend
keys_unlocked || fail "the backend does not open the keys before the rotation"
rm -rf "$work/stick2" && mkdir "$work/stick2"
host scripts/backup/escrow.sh usb "$work/stick2" >/dev/null
second="$work/stick2/privateforge-escrow.txt"
host scripts/backup/escrow.sh verify "$second" >/dev/null
refuses "nothing was changed" host scripts/rotate_kek.sh --operation 00000000-0000-0000-0000-000000000001
host scripts/backup/escrow.sh verify "$second" >/dev/null || fail "a refused rotation changed the key"
before="$(compose ps -q backend)"
operation="$(granted kek_rotation "ROTATE THE KEK" "{}")"
host scripts/rotate_kek.sh --operation "$operation"
[[ "$(compose ps -q backend)" != "$before" ]] || fail "the backend was not started again"
keys_unlocked || fail "the backend does not open the keys after the rotation"
refuses "the KEK is not the current one" host scripts/backup/escrow.sh verify "$second"
pfctl restore-check | tail -n 1 | jq -e '.conversations == 10 and .index_entries == 39' >/dev/null ||
  fail "the content cannot be read with the new KEK"
echo "PASS: restore_test: new KEK, the escrow has to be written again"

# -- a damaged repository ------------------------------------------------------------
pack="$(as_root find "$PF_BACKUP_DIR/data" -type f | sort | head -n 1)"
as_root rm -f "$pack"
refuses "FAIL: backup" host scripts/backup/backup.sh
status backup '.ok == false' || fail "a damaged repository is not reported"
echo "PASS: restore_test: a damaged repository is noticed"
