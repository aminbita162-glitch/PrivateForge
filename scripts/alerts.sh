#!/usr/bin/env bash
# Alerts (Phase 15 D3, DEV-2): there is no way out for mail, so the owner is told by a banner in
# the application, by run/alerts.log and, when configured, by a command on this host.
# Run it every ten minutes from the scheduler of the host (docs/operations.md).
#
# Facts of the host: the reconciliation with the number of refused requests (scripts/reconcile.sh)
# and the last backup and restore drill (run/status/{backup,restore_drill}.json, written by their
# scripts as {"ok": true, "at": "<RFC 3339 time>"}). `pfctl alerts check` adds the facts of the
# database and the backend and applies the rules (backend/app/services/observability/alerts.py).
#
# PF_ALERT_CMD (environment or .env): absolute path of an executable. It is started without a
# shell for every new alert, always with three arguments: code, severity, detail. It gets 30 s.
# Output: active alerts. Exit: 0 checked, 1 the backend could not be asked (that is an alert too).
# Usage: scripts/alerts.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
load_settings PF_VPN_BIND_IP PF_ALERT_CMD
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
state="$root/run/alerts/state.json"
history="$root/run/alerts.log"
limit_s=30

if ! command -v jq >/dev/null 2>&1; then
  echo "FAIL: alerts: jq not found" >&2
  exit 1
fi
ensure_alerts_dir
now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

note() {
  printf '%s %s\n' "$now" "$*" >>"$history"
}

# A file that is missing is null (that job does not exist yet); a damaged one is a failed run.
outcome() {
  if [[ ! -e "run/status/$1.json" ]]; then
    echo null
  elif ! jq -ce '{ok: (.ok == true), at: (.at | strings)}' "run/status/$1.json" 2>/dev/null; then
    jq -cn --arg at "$now" '{ok: false, at: $at}'
  fi
}

notify() { # notify <code> <severity> <detail>
  if [[ -z "${PF_ALERT_CMD:-}" ]]; then return 0; fi
  if [[ "$PF_ALERT_CMD" != /* || ! -f "$PF_ALERT_CMD" || ! -x "$PF_ALERT_CMD" ]]; then
    note "NOTIFY_FAILED PF_ALERT_CMD is not the absolute path of an executable"
    return 0
  fi
  local pid waited=0 rc=0
  "$PF_ALERT_CMD" "$1" "$2" "$3" </dev/null >/dev/null 2>&1 &
  pid=$!
  while kill -0 "$pid" 2>/dev/null && [[ $waited -lt $limit_s ]]; do
    sleep 1
    waited=$((waited + 1))
  done
  kill -KILL "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || rc=$?
  if [[ $rc -ne 0 ]]; then note "NOTIFY_FAILED $1 exit $rc"; fi
}

rc=0
report="$(scripts/reconcile.sh 2>/dev/null)" || rc=$?
case "$rc" in
  0) reconciled=true ;;
  1) reconciled=false ;;
  *) reconciled=null ;;
esac
denied="$(sed -n 's/^EGRESS denied=\([0-9][0-9]*\)$/\1/p' <<<"$report")"
previous="$(jq -ce 'select(type == "object")' "$state" 2>/dev/null || echo null)"
facts="$(jq -cn --argjson denied "${denied:-null}" --argjson reconciled "$reconciled" \
  --argjson backup "$(outcome backup)" --argjson drill "$(outcome restore_drill)" \
  --argjson previous "$previous" \
  '{egress_denied: $denied, reconciled: $reconciled, backup: $backup, restore_drill: $drill,
    previous: $previous}')"

asked=0
check() {
  docker compose --profile core exec -T backend python -m app.cli.main alerts check <<<"$1" \
    2>/dev/null | jq -ce 'select(.state.checked_at != null)'
}
if ! result="$(check "$facts")"; then
  # A state that the rules do not know (an older version, a damaged file) must not block them.
  if ! result="$(check "$(jq -c '.previous = null' <<<"$facts")")"; then
    asked=1
    result="$(jq -cn --arg now "$now" --argjson previous "$previous" '
      ($previous.alerts // []) as $old
      | ($old | map(select(.code == "SOURCE_UNAVAILABLE" and .severity == "critical"))) as $known
      | {code: "SOURCE_UNAVAILABLE", severity: "critical",
         detail: "the backend or its database does not answer", since: ($known[0].since // $now)}
      | . as $alert
      | {state: {checked_at: $now, keys: null,
                 alerts: (($old | map(select(.code != "SOURCE_UNAVAILABLE"))) + [$alert])},
         raised: (if ($known | length) > 0 then [] else [$alert] end), cleared: []}')"
  fi
fi

part="$(mktemp "$root/run/alerts/.state.XXXXXX")"
trap 'rm -f "$part"' EXIT
jq -c .state <<<"$result" >"$part"
# Codes and numbers only; the backend reads it as another user.
chmod 0644 "$part"
mv "$part" "$state"

while IFS=$'\t' read -r code severity detail; do
  if [[ -z "$code" ]]; then continue; fi
  note "RAISED $code $severity $detail"
  notify "$code" "$severity" "$detail"
done < <(jq -r '.raised[] | [.code, .severity, .detail] | @tsv' <<<"$result")
while IFS= read -r code; do
  note "CLEARED $code"
done < <(jq -r '.cleared[]' <<<"$result")

jq -r '.state.alerts | if length == 0 then "alerts: none"
  else .[] | "ALERT \(.code) \(.severity) \(.detail)" end' <<<"$result"
exit "$asked"
