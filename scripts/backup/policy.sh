#!/usr/bin/env bash
# Retention and second copy of the backup (Phase 16 D1, D5). A change is an operation of class C2:
# request "backup_policy" with the same values on the page "System", wait, sign, then run this with
# the id of the operation (RB-10). backup.sh checks the approval again before it removes anything.
# Usage: scripts/backup/policy.sh show
#        scripts/backup/policy.sh set --operation ID [--keep-daily N] [--keep-weekly N]
#                                     [--keep-monthly N] [--offsite DIR]
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
usage() {
  echo "usage: $0 show | set --operation ID [--keep-daily N] [--keep-weekly N] [--keep-monthly N] [--offsite DIR]" >&2
  exit 2
}

command="${1:-}"
[[ $# -gt 0 ]] && shift
if [[ ! -e "$pf_policy" ]]; then
  echo "FAIL: policy: run scripts/backup/init.sh first" >&2
  exit 1
fi
case "$command" in
  show)
    [[ $# -eq 0 ]] || usage
    jq . "$pf_policy"
    exit 0
    ;;
  set) ;;
  *) usage ;;
esac
backup_preflight
operation=""
daily=14 weekly=8 monthly=12 offsite=""
while [[ $# -gt 1 ]]; do
  case "$1" in
    --operation) operation="$2" ;;
    --keep-daily) daily="$2" ;;
    --keep-weekly) weekly="$2" ;;
    --keep-monthly) monthly="$2" ;;
    --offsite) offsite="$2" ;;
    *) usage ;;
  esac
  shift 2
done
[[ $# -eq 0 && -n "$operation" && "$daily$weekly$monthly" =~ ^[0-9]+$ ]] || usage
params="$(jq -cn --argjson d "$daily" --argjson w "$weekly" --argjson m "$monthly" --arg o "$offsite" \
  '{keep_daily: $d, keep_weekly: $w, keep_monthly: $m, offsite: $o}')"
pfctl operations claim --kind backup_policy --params "$params" --id "$operation" 2>/dev/null
part="$(mktemp)"
trap 'rm -f "$part"' EXIT
jq --arg id "$operation" '. + {operation: $id}' <<<"$params" >"$part"
private_copy "$part" "$pf_policy"
echo "policy: changed"
