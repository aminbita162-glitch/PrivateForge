#!/usr/bin/env bash
# Escrow of the two secrets without which no backup can be read (ADR-013, Phase 16 D2): the backup
# password and the KEK. One copy on paper, one on a USB stick, in different places (RB-10).
#   show                       prints the escrow text, only on a terminal: copy it by hand
#   usb DIR                    writes it to DIR/privateforge-escrow.txt
#   verify FILE|-              does this text (typed from the paper, or from the stick) still fit?
#   write FILE DIR             a restore: writes DIR/restic_password and DIR/kek_keyfile
#   regenerate --operation ID  new backup password (class C2, RB-10); the old escrow is void
# With attended unlock there is no key file: the passphrase is only in the head of the owner, so
# the text has a line on which it has to be written by hand.
# Splitting the secrets between several people (Shamir) is a manual procedure in RB-10 (OD-11).
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"
# shellcheck source=scripts/lib/secret_files.sh
source "$root/scripts/lib/secret_files.sh"
# shellcheck source=scripts/lib/backup.sh
source "$root/scripts/lib/backup.sh"
secrets="$root/run/secrets"
umask 077

fail() {
  echo "FAIL: escrow: $1" >&2
  exit 1
}
usage() {
  echo "usage: $0 show | usb DIR | verify FILE|- | write FILE DIR | regenerate --operation ID" >&2
  exit 2
}
hex_of() {
  od -An -v -tx1 "$1" | tr -d ' \n'
}
grouped() {
  sed 's/..../& /g; s/ $//' <<<"$1"
}
check_digits() { # check_digits <password> <kek>
  printf '%s:%s' "$1" "$2" | openssl dgst -sha256 -r | cut -c1-8
}
escrow_text() {
  [[ -r "$secrets/restic_password" ]] || fail "no backup password (scripts/backup/init.sh; Linux: as root)"
  local password kek=none
  password="$(cat "$secrets/restic_password")"
  if [[ -s "$secrets/kek_keyfile" ]]; then kek="$(hex_of "$secrets/kek_keyfile")"; fi
  echo "PrivateForge escrow, $(date -u +%Y-%m-%d)"
  echo "backup-password: $(grouped "$password")"
  if [[ "$kek" == none ]]; then
    echo "kek: none"
    echo "KEK passphrase (write it by hand):"
  else
    echo "kek: $(grouped "$kek")"
  fi
  echo "check: $(check_digits "$password" "$kek")"
}
field() { # field <name>: value of a line, without spaces; reads $text
  sed -n "s/^[[:space:]]*$1:[[:space:]]*//p" <<<"$text" | tr -d '[:space:]' | tr 'A-F' 'a-f'
}
# Sets password and kek from the text; a typing error is told apart from a wrong secret.
parse() {
  local text
  if [[ "$1" == - ]]; then text="$(cat)"; else text="$(cat "$1" 2>/dev/null)" || fail "cannot read the file"; fi
  password="$(field backup-password)"
  kek="$(field kek)"
  if [[ ! "$password" =~ ^[0-9a-f]{64}$ || ! "$kek" =~ ^([0-9a-f]{64}|none)$ ]]; then
    fail "the text is not complete: 64 letters and digits after backup-password and after kek"
  fi
  if [[ "$(field check)" != "$(check_digits "$password" "$kek")" ]]; then
    fail "typing error: the check digits do not fit"
  fi
}

case "${1:-}" in
  show)
    [[ $# -eq 1 ]] || usage
    if [[ ! -t 1 ]]; then fail "the secrets are shown only on a terminal; nothing done"; fi
    escrow_text
    ;;
  usb)
    [[ $# -eq 2 ]] || usage
    [[ -d "$2" ]] || fail "$2 is no directory"
    target="$(cd "$2" && pwd -P)"
    if [[ "$target/" == "$(pwd -P)/"* ]]; then fail "not into the checkout"; fi
    file="$target/privateforge-escrow.txt"
    text="$(escrow_text)"
    rm -f "$file"
    printf '%s\n' "$text" >"$file"
    chmod 0400 "$file" 2>/dev/null || true
    echo "escrow: written to $file. Take the stick away; whoever has it can read every backup."
    ;;
  verify)
    [[ $# -eq 2 ]] || usage
    parse "$2"
    live=none
    if [[ -s "$secrets/kek_keyfile" ]]; then live="$(hex_of "$secrets/kek_keyfile")"; fi
    [[ "$password" == "$(cat "$secrets/restic_password")" ]] || fail "the backup password is not the current one"
    [[ "$kek" == "$live" ]] || fail "the KEK is not the current one"
    echo "PASS: escrow: the text fits. Confirm it in the settings of the application."
    ;;
  write)
    [[ $# -eq 3 && -d "$3" ]] || usage
    parse "$2"
    printf '%s' "$password" >"$3/.restic_password.part"
    pf_secret_finish "$3/.restic_password.part"
    mv -f "$3/.restic_password.part" "$3/restic_password"
    if [[ "$kek" != none ]]; then
      # The shell cannot hold raw bytes, so every pair of digits is written on its own.
      for ((at = 0; at < 64; at += 2)); do
        printf '%b' "\\x${kek:at:2}"
      done >"$3/.kek_keyfile.part"
      [[ "$(hex_of "$3/.kek_keyfile.part")" == "$kek" ]] || fail "the key file could not be written"
      pf_secret_finish "$3/.kek_keyfile.part"
      mv -f "$3/.kek_keyfile.part" "$3/kek_keyfile"
    fi
    echo "escrow: secrets written to $3 (not shown)"
    ;;
  regenerate)
    [[ $# -eq 3 && "$2" == --operation ]] || usage
    backup_preflight
    restic cat config >/dev/null || fail "the current password does not open the repository"
    pfctl operations claim --kind escrow_regeneration --id "$3" 2>/dev/null
    next="$(mktemp -d "$root/run/.escrow.XXXXXX")"
    trap 'rm -rf "$next"' EXIT
    chmod 0755 "$next"
    openssl rand -hex 32 | tr -d '\n' >"$next/password"
    pf_secret_finish "$next/password"
    # restic replaces its key: the data stays, the old password opens nothing any more.
    pf_compose run --rm -T --no-deps -v "$next/password:/next:ro" backup --no-cache \
      key passwd --new-password-file /next </dev/null >/dev/null
    mv -f "$next/password" "$secrets/restic_password"
    restic cat config >/dev/null || fail "the new password does not open the repository"
    echo "escrow: new backup password. Write paper and stick again now: $0 show"
    echo "escrow: a second copy (offsite) keeps the old password until it is made anew (RB-10)"
    ;;
  *) usage ;;
esac
