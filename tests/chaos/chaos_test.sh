#!/usr/bin/env bash
# Chaos suite CH-1 to CH-11 (Phase 17 D2, G28) on a stack of its own: the real backend, worker,
# database and egress gateway, a stub of the local model, and a mock of the external provider
# behind the gateway (docker-compose.local-only.yml), with a small files volume in memory
# (docker-compose.chaos.yml). Every step breaks one thing, checks what a user sees, repairs it and
# checks that everything works again. The numbers are those of the directive, the order is not.
# Fast tests of the same rules: backend/tests (test_environment_errors, files/test_queue,
# chat/test_streaming, auth/test_sessions, chat/test_privacy_path), tests/chat/test_files_sql.
# Usage: tests/chaos/chaos_test.sh   (by scripts/net.sh chaos; no other "pf" stack may exist)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=tests/net/mock_provider.sh
source "$root/tests/net/mock_provider.sh"
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
state="$root/.cache/ci/local-only"
work="$(mktemp -d "${TMPDIR:-/tmp}/pf-chaos.XXXXXX")"
services=(backend worker ollama openai-mock)

compose() {
  docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.local-only.yml \
    -f docker-compose.chaos.yml --profile full --profile maintenance "$@"
}
pfctl() {
  compose exec -T backend python -m app.cli.main "$@" </dev/null
}
sql() { # sql <statement> [<database>]
  compose exec -T postgres psql --no-psqlrc --quiet --tuples-only --no-align -v ON_ERROR_STOP=1 \
    --username postgres --dbname "${2:-pf}" -c "$1" </dev/null
}
client() { # client <command> [arguments]: one JSON object
  docker run --rm --network pf_net_web --read-only --user 65534:65534 --cap-drop ALL \
    -e PYTHONDONTWRITEBYTECODE=1 -v "$root/tests/chaos/client.py:/client.py:ro" \
    -v "$work/session:/session:ro" "$(pf_image python)" python /client.py "$@"
}
fail() {
  echo "FAIL: chaos: $*" >&2
  exit 1
}
expect() { # expect <JSON> <jq condition> <what>
  jq -e "$2" >/dev/null <<<"$1" || fail "$3: $(cut -c1-400 <<<"$1")"
}
eventually() { # eventually <seconds> <what> <command...>
  local deadline=$((SECONDS + $1)) what="$2"
  shift 2
  until "$@" >/dev/null 2>&1; do
    [[ $SECONDS -lt $deadline ]] || fail "$what: not within the time limit"
    sleep 0.5
  done
}
is() { # is <SQL> <value>
  [[ "$(sql "$1")" == "$2" ]]
}
conversation() {
  client conversation "$1" | jq -er .body.id
}
send() { # send <conversation> <text> [<file id>]
  # A busy host can take longer than the 2 s of the redactor. Then nothing is sent or stored
  # (CH-10), so the question may be asked again.
  local answer
  for _ in {1..6}; do
    answer="$(client send "$@")"
    jq -e '.code == "REDACTOR_UNAVAILABLE"' >/dev/null <<<"$answer" || break
    sleep 3
  done
  printf '%s\n' "$answer"
}
ask() { # ask <conversation> <text> <what>: must be answered completely
  expect "$(send "$1" "$2")" '.status == "COMPLETED"' "$3"
}
provider_requests() {
  compose logs --no-color --no-log-prefix openai-mock | awk '/^REQUEST / { n++ } END { print n + 0 }'
}
fill() { # fill <free bytes that stay>: the files volume of the running backend
  compose exec -T backend python - "$1" <<'PY'
import os
import sys

free = os.statvfs("/var/lib/pf/files")
with open("/var/lib/pf/files/filler", "ab") as filler:
    left = free.f_bavail * free.f_frsize - int(sys.argv[1])
    filler.write(bytes(max(left, 0)))
PY
}
unfill() {
  compose exec -T backend rm -f /var/lib/pf/files/filler </dev/null
}
restarts() {
  docker inspect --format '{{.RestartCount}}' "$(compose ps -aq "$1")"
}

cleanup() {
  local rc=$?
  jobs -p | while read -r pid; do kill "$pid" 2>/dev/null || true; done
  if [[ $rc -ne 0 ]]; then
    compose ps -a || true
    compose logs --no-color --tail 80 backend worker postgres openai-mock egress-gateway || true
  fi
  if [[ -f "$pf_marker" ]] && ! foreign_stack; then
    compose down --volumes --remove-orphans --timeout 20 || true
    rm -f "$pf_marker"
  fi
  as_root rm -rf run/status run/alerts/state.json run/alerts.log
  rm -rf "$work" "$state"
  exit "$rc"
}
claim_stack
trap cleanup EXIT
render_run_files
mock_provider_files "$state" "$work"
mkdir -p .cache/models/embedding
build_images compose build backend worker egress-gateway unbound
compose up --detach --wait --wait-timeout 240 "${services[@]}"
pfctl migrate
pfctl init-keys
pfctl models set --profile Fast --model-id synthetic-model --api-flavor responses \
  --context-window 32000 --max-output-tokens 1024 --price-in 0.000001 --price-out 0.000001
pfctl models enable --profile Fast
pfctl models set --profile Local --model-id stub-text:latest \
  --context-window 8192 --max-output-tokens 256
pfctl models enable --profile Local
# The keys exist now: the restarted backend unlocks itself from the keyfile.
compose restart backend
compose up --detach --wait --wait-timeout 120 "${services[@]}"
# The image prepares these two for a volume on a disk; the one in memory starts empty.
compose exec -T backend install -d -g 10100 -m 2770 /var/lib/pf/files/q /var/lib/pf/files/c </dev/null
compose exec -T backend python - session <tests/net/local_only_scenarios.py >"$work/session"
chmod 0755 "$work"
chmod 0644 "$work/session"
local_only="$(conversation LOCAL_ONLY)"
sensitive="$(conversation SENSITIVE)"
redactor_ready() { client send "$sensitive" "Is the redactor ready?" | jq -e '.status == "COMPLETED"'; }
eventually 120 "the first external answer" redactor_ready
ask "$local_only" "Hello" "the first local answer"
echo "PASS: chaos: the stack answers through both ways"

# -- CH-1: the provider ends the connection in the middle of an answer -----------------
usage="$(sql "SELECT count(*) FROM usage_ledger")"
sent="$(provider_requests)"
answer="$(send "$sensitive" "Please answer: chaos-cut")"
expect "$answer" '.status == "PARTIAL" and (.text | startswith("word0")) and .error != null' "CH-1"
is "SELECT count(*) FROM usage_ledger" "$((usage + 1))" || fail "CH-1: billed more than once"
[[ "$(provider_requests)" -eq $((sent + 1)) ]] || fail "CH-1: sent more than once"
is "SELECT coalesce(sum(reserved_usd), 0) = 0 FROM budget_state" t || fail "CH-1: money stays reserved"
ask "$sensitive" "And now?" "CH-1: the next question"
echo "PASS CH-1: provider cut in the middle => PARTIAL, one request, billed once"

# -- CH-9: the clock ----------------------------------------------------------------
compose exec -T backend python - <tests/chaos/clock_drift.py

# -- CH-10: the redactor dies --------------------------------------------------------
sent="$(provider_requests)"
rows="$(sql "SELECT count(*) FROM egress_audit")"
compose exec -T backend python - <<'PY'
import os
import signal
from pathlib import Path

killed = 0
for entry in Path("/proc").iterdir():
    if entry.name.isdigit() and b"spawn_main" in (entry / "cmdline").read_bytes():
        os.kill(int(entry.name), signal.SIGKILL)
        killed += 1
raise SystemExit(0 if killed == 2 else f"killed {killed} redactor processes, expected 2")
PY
answer="$(client send "$sensitive" "Mail sara@example.org")"
expect "$answer" '.http == 503 and .code == "REDACTOR_UNAVAILABLE"' "CH-10"
[[ "$(provider_requests)" -eq "$sent" ]] || fail "CH-10: something was sent"
is "SELECT count(*) FROM egress_audit" "$rows" || fail "CH-10: a send was recorded"
eventually 120 "CH-10: the redactor comes back" redactor_ready
echo "PASS CH-10: redactor killed => 503, nothing sent, back without a restart"

# -- CH-7: the egress gateway is gone ---------------------------------------------------
compose stop --timeout 5 egress-gateway
sent="$(provider_requests)"
answer="$(send "$sensitive" "Anybody outside?")"
expect "$answer" '.status == "FAILED" and .error != null and .text == ""' "CH-7"
[[ "$(provider_requests)" -eq "$sent" ]] || fail "CH-7: a way around the gateway"
ask "$local_only" "Still there?" "CH-7: local answers"
compose up --detach --wait --wait-timeout 60 egress-gateway
ask "$sensitive" "Back again?" "CH-7: after the repair"
echo "PASS CH-7: egress gateway stopped => external profiles fail, local ones answer"

# -- CH-5: the local model is gone --------------------------------------------------------
sent="$(provider_requests)"
compose kill ollama
answer="$(send "$local_only" "Hello?")"
expect "$answer" '.status == "FAILED" and .error == "PROVIDER_UNAVAILABLE"' "CH-5"
[[ "$(provider_requests)" -eq "$sent" ]] || fail "CH-5: a local question went outside"
compose up --detach --wait --wait-timeout 60 ollama
ask "$local_only" "Hello again" "CH-5: after the repair"
echo "PASS CH-5: local model killed => clear error, nothing sent outside"

# -- CH-3 and CH-8: the volume runs full ---------------------------------------------------
used_over_limit() {
  compose exec -T backend python -c 'import shutil
usage = shutil.disk_usage("/var/lib/pf/files")
raise SystemExit(usage.used / usage.total <= 0.85)' </dev/null
}
ran_alerts() { as_root env "PF_VPN_BIND_IP=$PF_VPN_BIND_IP" scripts/alerts.sh; }
if grep -q DISK_FULL < <(ran_alerts); then fail "CH-8: an alert before the disk is full"; fi
fill 800000
used_over_limit || fail "CH-8: the volume is not above the limit"
grep -q '^ALERT DISK_FULL critical ' < <(ran_alerts) || fail "CH-8: no alert above 85 %"
ask "$local_only" "Under disk pressure" "CH-8: the chat"
pfctl db-check
pfctl audit verify
echo "PASS CH-8: more than 85 % used => alert, the database is intact"
files="$(sql "SELECT count(*) FROM files")"
fill 0
expect "$(client upload "$local_only" text)" '.http == 507 and .code == "INSUFFICIENT_STORAGE"' "CH-3"
is "SELECT count(*) FROM files" "$files" || fail "CH-3: a row without bytes"
ask "$local_only" "Without files" "CH-3: the chat"
ask "$sensitive" "Without files" "CH-3: the external chat"
unfill
if grep -q DISK_FULL < <(ran_alerts); then fail "CH-8: the alert does not end"; fi
echo "PASS CH-3: full volume => upload 507, no row, the chat goes on"

# -- CH-4: the volume and the database fail while a job waits ---------------------------------
finished() { is "SELECT scan_status || ' ' || parse_status FROM files WHERE id = '$1'" "CLEAN COMPLETED"; }
job_waits() { is "SELECT count(*) FROM jobs WHERE state = 'QUEUED' AND attempts > 0 AND last_error = 'VaultFullError'" 1; }
before="$(restarts worker)"
docker pause "$(compose ps -q worker)" >/dev/null
answer="$(client upload "$local_only" text)"
expect "$answer" '.http == 201' "CH-4: upload"
file_id="$(jq -r .body.file.id <<<"$answer")"
fill 0
docker unpause "$(compose ps -q worker)" >/dev/null
eventually 60 "CH-4: the job waits for its next attempt" job_waits
compose kill postgres
sleep 10
compose up --detach --wait --wait-timeout 60 postgres
unfill
eventually 120 "CH-4: the file is finished" finished "$file_id"
is "SELECT count(*) FROM jobs WHERE state = 'ERROR'" 0 || fail "CH-4: a lost job"
[[ "$(restarts worker)" == "$before" ]] || fail "CH-4: the worker crashed"
echo "PASS CH-4: full volume and lost database => the job waits, tries again and is done"

# -- CH-6: the worker dies during OCR -----------------------------------------------------
reading() { is "SELECT scan_status || ' ' || parse_status FROM files WHERE id = '$1'" "CLEAN PENDING"; }
answer="$(client upload "$local_only" picture)"
expect "$answer" '.http == 201' "CH-6: upload"
file_id="$(jq -r .body.file.id <<<"$answer")"
eventually 60 "CH-6: the picture is being read" reading "$file_id"
compose kill worker
reading "$file_id" || fail "CH-6: the picture was finished before the kill"
expect "$(send "$local_only" "What is it?" "$file_id")" '.http == 409' "CH-6: an unread picture is used"
# The next worker takes the job over after five minutes; the lock is made that old here.
sql "UPDATE jobs SET locked_at = locked_at - interval '6 minutes' WHERE state = 'RUNNING'"
compose up --detach --wait --wait-timeout 120 worker
read_again() { is "SELECT parse_status IN ('COMPLETED', 'UNRELIABLE') FROM files WHERE id = '$1'" t; }
eventually 180 "CH-6: the next worker reads the picture" read_again "$file_id"
is "SELECT count(*) FROM jobs WHERE state = 'ERROR'" 0 || fail "CH-6: a lost job"
echo "PASS CH-6: worker killed during OCR => picture blocked, the job comes back"

# -- CH-2: the database is gone for 30 seconds ----------------------------------------------
chunks() { [[ "$(sql "SELECT count(*) FROM message_chunks c JOIN messages m ON m.id = c.message_id WHERE m.status = 'STREAMING'")" -ge "$1" ]]; }
slow="$(conversation SENSITIVE)"
send "$slow" "Please answer: chaos-slow" >"$work/slow.json" &
reader=$!
eventually 60 "CH-2: an answer is running" chunks 2
before="$(restarts backend)"
compose kill postgres
down=$SECONDS
for path in /conversations "/conversations/$slow/tree" /models; do
  expect "$(client get "$path")" '.http == 503 and .seconds < 5' "CH-2: GET $path"
done
expect "$(client send "$local_only" "Hello?")" '.http == 503 and .seconds < 5' "CH-2: a question"
expect "$(client get /health)" '.http == 200 and .body.db == "down"' "CH-2: health"
wait "$reader"
expect "$(cat "$work/slow.json")" '.status == "PARTIAL"' "CH-2: the running answer"
while [[ $((SECONDS - down)) -lt 30 ]]; do sleep 1; done
compose up --detach --wait --wait-timeout 60 postgres
eventually 30 "CH-2: the backend reads again" is "SELECT 1" 1
expect "$(client get /conversations)" '.http == 200' "CH-2: after the repair"
ask "$slow" "Go on" "CH-2: the interrupted conversation"
ask "$local_only" "Go on" "CH-2: another conversation"
expect "$(client tree "$slow")" \
  '[.messages[].status] == ["COMPLETED", "PARTIAL", "COMPLETED", "COMPLETED"]' "CH-2: messages"
half="SELECT count(*) FROM messages q WHERE q.role = 'user'
  AND NOT EXISTS (SELECT FROM messages a WHERE a.parent_id = q.id AND a.role = 'assistant')"
is "$half" 0 || fail "CH-2: a question without an answer"
[[ "$(restarts backend)" == "$before" ]] || fail "CH-2: the backend crashed"
echo "PASS CH-2: database gone for 30 s => 503 at once, back by itself, no half messages"

# -- CH-11: kill -9 during a migration and during an answer -------------------------------------
sql "CREATE DATABASE pf_chaos OWNER pf_owner"
# An open transaction that creates the same table holds the migration in its middle.
sql "BEGIN; CREATE TABLE messages (id int); SELECT pg_sleep(120)" pf_chaos >/dev/null 2>&1 &
blocker=$!
waiting="SELECT count(*) > 0 FROM pg_stat_activity WHERE datname = 'pf_chaos'"
eventually 20 "CH-11: the blocker" is "$waiting AND query LIKE '%pg_sleep%'" t
compose run --detach --no-deps --name pf-chaos-migrate -e PF_DB_NAME=pf_chaos pfctl migrate >/dev/null
eventually 60 "CH-11: the migration waits" is "$waiting AND usename = 'pf_owner' AND wait_event_type = 'Lock'" t
docker kill --signal KILL pf-chaos-migrate >/dev/null
docker rm --force pf-chaos-migrate >/dev/null 2>&1 || true
sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'pf_chaos'" >/dev/null
wait "$blocker" 2>/dev/null || true
is "SELECT 1" 1
[[ "$(sql "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'" pf_chaos)" == 0 ]] ||
  fail "CH-11: half of a migration is left"
compose run --rm -T --no-deps -e PF_DB_NAME=pf_chaos pfctl migrate </dev/null
compose run --rm -T --no-deps -e PF_DB_NAME=pf_chaos pfctl db-check </dev/null
sql "DROP DATABASE pf_chaos WITH (FORCE)"

crashed="$(conversation SENSITIVE)"
send "$crashed" "Please answer: chaos-slow" >"$work/crash.json" &
reader=$!
eventually 60 "CH-11: an answer is running" chunks 2
compose kill backend
wait "$reader"
expect "$(cat "$work/crash.json")" '.status == null' "CH-11: the reader saw an end"
is "SELECT count(*) FROM messages WHERE status = 'STREAMING'" 1 || fail "CH-11: nothing was cut"
compose up --detach --wait --wait-timeout 120 backend
# Nobody opens the conversation: the start itself finishes the answer.
eventually 60 "CH-11: the recovery" is "SELECT count(*) FROM messages WHERE status = 'STREAMING'" 0
is "SELECT status || ' ' || error_code FROM messages WHERE conversation_id = '$crashed' AND role = 'assistant'" \
  "PARTIAL STREAM_INTERRUPTED" || fail "CH-11: the state of the answer"
is "SELECT coalesce(sum(reserved_usd), 0) = 0 FROM budget_state" t || fail "CH-11: money stays reserved"
tree="$(client get "/conversations/$crashed/tree")"
expect "$tree" '.body.messages[1].content | startswith("word0 word1")' "CH-11: the text that had arrived"
eventually 120 "CH-11: the redactor is loaded again" redactor_ready
ask "$crashed" "Go on" "CH-11: the conversation"
pfctl audit verify
echo "PASS CH-11: kill -9 during a migration and an answer => consistent, PARTIAL after the start"
echo "PASS: chaos: CH-1 to CH-11"
