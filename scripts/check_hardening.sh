#!/usr/bin/env bash
# Container hardening check (Phase 3 D5, gate G22) over the running "pf" stack via
# docker inspect: numeric User, ReadonlyRootfs (where C1.5 demands it), CapDrop ALL,
# no-new-privileges, PidsLimit, Memory, not privileged, no host network/PID/IPC, no
# docker.sock mount; backend/worker images contain no compiler. Exit 0 only if all PASS.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

# service:expected-user:read_only
expected=(
  "caddy:1000:1000:true"
  "backend:10001:10001:true"
  "worker:10002:10002:true"
  "postgres:999:999:false"
  "egress-gateway:13:13:true"
  "unbound:101:102:true"
)
# The local model server runs only in the FULL profile (Phase 11).
if [[ -n "$(docker compose --profile full ps -q ollama)" ]]; then
  expected+=("ollama:10003:10003:true")
fi
# The voice profile (Phase 14).
if [[ -n "$(docker compose --profile voice ps -q stt)" ]]; then
  expected+=("stt:10004:10004:true" "tts:10005:10005:true")
fi
# The observability services of the FULL profile (Phase 15).
if [[ -n "$(docker compose --profile full ps -q grafana)" ]]; then
  expected+=("prometheus:65534:65534:true" "loki:10001:10001:true" "grafana:472:472:true")
fi
pass=0
fail=0
check() {
  local ok="$1" text="$2"
  if [[ "$ok" == yes ]]; then
    printf 'PASS %s\n' "$text"
    pass=$((pass + 1))
  else
    printf 'FAIL %s\n' "$text"
    fail=$((fail + 1))
  fi
}
yes_if() { if "$@"; then echo yes; else echo no; fi; }

for entry in "${expected[@]}"; do
  IFS=: read -r svc uid gid want_ro <<<"$entry"
  cid="$(docker compose --profile full --profile voice ps -q "$svc")"
  if [[ -z "$cid" ]]; then
    check no "$svc: container running"
    continue
  fi
  fmt='{{.Config.User}}|{{.HostConfig.ReadonlyRootfs}}|{{json .HostConfig.CapDrop}}|{{json .HostConfig.CapAdd}}|{{json .HostConfig.SecurityOpt}}|{{.HostConfig.PidsLimit}}|{{.HostConfig.Memory}}|{{.HostConfig.Privileged}}|{{.HostConfig.NetworkMode}}|{{.HostConfig.PidMode}}|{{.HostConfig.IpcMode}}|{{range .Mounts}}{{.Source}} {{end}}'
  IFS='|' read -r user ro capdrop capadd secopt pids mem priv netmode pidmode ipcmode mounts \
    <<<"$(docker inspect "$cid" --format "$fmt")"
  check "$(yes_if test "$user" == "$uid:$gid")" "$svc: User $user (wanted $uid:$gid)"
  check "$(yes_if test "$ro" == "$want_ro")" "$svc: ReadonlyRootfs $ro (wanted $want_ro)"
  check "$(yes_if test "$capdrop" == '["ALL"]')" "$svc: CapDrop $capdrop"
  check "$(yes_if test "$capadd" == null -o "$capadd" == '[]')" "$svc: CapAdd $capadd"
  check "$(yes_if grep -q '"no-new-privileges:true"' <<<"$secopt")" "$svc: SecurityOpt $secopt"
  check "$(yes_if test "${pids:-0}" -gt 0)" "$svc: PidsLimit $pids"
  check "$(yes_if test "${mem:-0}" -gt 0)" "$svc: Memory $mem"
  check "$(yes_if test "$priv" == false)" "$svc: Privileged $priv"
  check "$(yes_if test "$netmode" != host -a "$pidmode" != host -a "$ipcmode" != host)" \
    "$svc: no host network/pid/ipc ($netmode/${pidmode:-private}/$ipcmode)"
  check "$(yes_if test "${mounts/docker.sock/}" == "$mounts")" "$svc: no docker.sock mount"
done

for svc in backend worker; do
  cid="$(docker compose --profile core ps -q "$svc")"
  [[ -n "$cid" ]] || continue
  found="$(docker exec "$cid" python -c \
    "import shutil; print(' '.join(t for t in ('gcc', 'cc', 'c++', 'g++', 'clang', 'make', 'ld') if shutil.which(t)))")"
  check "$(yes_if test -z "$found")" "$svc: no compiler in the image (${found:-none found})"
done

echo "check_hardening: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
