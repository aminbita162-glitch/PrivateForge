#!/usr/bin/env bash
# New KEK with a key file (unattended unlock), RB-05 and gate G11. Class C2: needs an authorized
# operation "kek_rotation" (RB-10). It stops backend and worker, wraps every key again in one
# transaction, puts the new key file in place and starts both again. The old key opens nothing in
# the running database any more, but every older backup still needs it: keep the old escrow.
# If it stops half way, both key files stay, and it says which one is the right one.
# Usage: scripts/rotate_kek.sh --operation ID   (postgres must be up; Linux: as root)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/secret_files.sh
source "$root/scripts/lib/secret_files.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
if [[ $# -ne 2 || "$1" != --operation ]]; then
  echo "usage: $0 --operation ID" >&2
  exit 2
fi
backup_preflight
current="$root/run/secrets/kek_keyfile"
next="$root/run/secrets/kek_keyfile.next"
fail() {
  echo "FAIL: rotate_kek: $1" >&2
  exit 1
}
[[ -s "$current" ]] || fail "no key file; with a passphrase use RB-05 section 3"
[[ ! -e "$next" ]] || fail "run/secrets/kek_keyfile.next is left from another run (RB-05 section 5)"
pfctl keys check 2>/dev/null || fail "the current key file does not open the keys"

running=()
while IFS= read -r service; do
  running+=("$service")
done < <(docker compose --profile core ps --services --status running | grep -xE 'backend|worker' || true)
start() {
  if [[ ${#running[@]} -eq 0 ]]; then return 0; fi
  docker compose --profile core up --detach --wait --wait-timeout 240 --no-deps --force-recreate "${running[@]}"
}
if [[ ${#running[@]} -gt 0 ]]; then
  docker compose --profile core stop "${running[@]}"
fi
(
  umask 077
  openssl rand 32 >"$next"
)
pf_secret_finish "$next"
if ! pf_compose run --rm -T --no-deps -v "$next:/next:ro" pfctl \
  keys rotate-kek --new-keyfile /next --operation "$2" </dev/null 2>/dev/null; then
  if pfctl keys check >/dev/null 2>&1; then
    rm -f "$next"
    start
    fail "nothing was changed"
  fi
  fail "the keys may be under run/secrets/kek_keyfile.next already (RB-05 section 5)"
fi
mv -f "$next" "$current"
pfctl keys check 2>/dev/null || fail "the new key file does not open the keys (RB-05 section 5)"
start
echo "rotate_kek: done. Now: scripts/backup/escrow.sh show, then scripts/backup/backup.sh"
