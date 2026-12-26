#!/usr/bin/env bash
# External digest of the audit chains (ADR-023, Phase 16 D6). Once a day the newest hash of both
# chains is appended to a file that only grows: on Linux the file has the attribute "append only"
# (chattr +a), so not even root can shorten or change it without taking the attribute away first.
# Whoever changes the database afterwards does not fit this file any more.
#   (no argument)  append today's line, creating the file when it is missing
#   verify         compare the database with every line (pfctl audit verify --heads), RB-12
# macOS has no such attribute: the script prints SKIP-DEV and does nothing.
# Environment: PF_WORM_DIR (default /var/lib/pf-worm). The CORE stack must be up. Linux: as root.
# Exit: 0 done, skipped or intact, 1 failure or mismatch, 2 usage.
# Usage: scripts/worm_digest.sh [verify]
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
load_settings PF_VPN_BIND_IP
export PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}"
dir="${PF_WORM_DIR:-/var/lib/pf-worm}"
file="$dir/heads.log"

pfctl() {
  docker compose --profile core exec -T backend python -m app.cli.main "$@" 2>/dev/null
}
append_only() {
  [[ "$(lsattr -d "$file" 2>/dev/null | cut -d' ' -f1)" == *a* ]]
}

case "${1:-append}" in
  append | verify) ;;
  *)
    echo "usage: $0 [verify]" >&2
    exit 2
    ;;
esac
if [[ "$(uname -s)" != Linux ]]; then
  echo "SKIP-DEV(needs Linux host): worm_digest: no append-only files on $(uname -s)"
  exit 0
fi
if [[ "$(id -u)" -ne 0 ]]; then
  echo "FAIL: worm_digest: must run as root (chattr +a)" >&2
  exit 1
fi

if [[ "${1:-append}" == verify ]]; then
  if [[ ! -s "$file" ]]; then
    echo "FAIL: worm_digest: $file is missing or empty" >&2
    exit 1
  fi
  if ! append_only; then
    echo "FAIL: worm_digest: $file is not append-only any more (RB-12)" >&2
    exit 1
  fi
  pfctl audit verify --heads - <"$file"
  exit
fi

line="$(pfctl audit head </dev/null | tail -n 1)" || line=""
if ! jq -e '(.at | type) == "string" and has("audit_log") and has("egress_audit")' \
  >/dev/null 2>&1 <<<"$line"; then
  echo "FAIL: worm_digest: the backend gave no heads" >&2
  exit 1
fi
if [[ ! -e "$file" ]]; then
  install -d -m 0700 "$dir"
  : >"$file"
  chmod 0600 "$file"
  if ! chattr +a "$file"; then
    rm -f "$file"
    echo "FAIL: worm_digest: the file system of $dir has no append-only files" >&2
    exit 1
  fi
fi
if ! append_only; then
  echo "FAIL: worm_digest: $file is not append-only any more (RB-12)" >&2
  exit 1
fi
printf '%s\n' "$line" >>"$file"
echo "worm_digest: $(wc -l <"$file" | tr -d ' ') lines in $file"
