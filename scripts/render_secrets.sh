#!/usr/bin/env bash
# Renders the file-based compose secrets into run/secrets (C1.5, Phase 3 D2).
#   DEV (default): RANDOM values generated on first run.
#   PROD: --sops <file> decrypts the values with "sops --decrypt" (keys below).
# Never prints a secret value. Refuses to overwrite: if any target exists it stops
# without touching anything (rotation is a runbook, RB-01 / RB-07).
# Files: openai_api_key (empty in DEV; the owner writes it, RB-01), kek_keyfile
# (raw 32 bytes), db_password, egress_proxy_auth ("backend:<password>", read by the
# backend), egress_proxy_passwd (htpasswd bcrypt line, read by Squid), pepper (raw
# 32 bytes). sops keys: openai_api_key, kek_keyfile_b64, db_password,
# egress_proxy_password, pepper_b64.
# Usage: scripts/render_secrets.sh [--dir <dir>] [--sops <file>]
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
# shellcheck source=scripts/lib/secret_files.sh
source "$root/scripts/lib/secret_files.sh"

dir="$root/run/secrets"
sops_file=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir)
      dir="$2"
      shift 2
      ;;
    --sops)
      sops_file="$2"
      shift 2
      ;;
    *)
      echo "usage: $0 [--dir <dir>] [--sops <file>]" >&2
      exit 2
      ;;
  esac
done

names=(openai_api_key kek_keyfile db_password egress_proxy_auth egress_proxy_passwd pepper)

for n in "${names[@]}"; do
  if [[ -e "$dir/$n" ]]; then
    echo "render_secrets: $dir/$n exists; refusing to overwrite (nothing changed)" >&2
    exit 1
  fi
done
pf_secret_preflight
for tool in openssl htpasswd; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "render_secrets: required tool not found: $tool" >&2
    exit 1
  fi
done
if [[ -n "$sops_file" ]] && ! command -v sops >/dev/null 2>&1; then
  echo "render_secrets: sops not found" >&2
  exit 1
fi

# The directory is listable (0755) so non-root callers can see which files exist;
# every secret file itself is 0440.
mkdir -p "$dir"
chmod 0755 "$dir"
umask 077
stage="$(mktemp -d "$dir/.stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT

sops_value() {
  sops --decrypt --extract "[\"$1\"]" "$sops_file"
}

if [[ -n "$sops_file" ]]; then
  sops_value openai_api_key >"$stage/openai_api_key"
  sops_value kek_keyfile_b64 | openssl base64 -d -A >"$stage/kek_keyfile"
  sops_value db_password >"$stage/db_password"
  sops_value egress_proxy_password >"$stage/proxy_password"
  sops_value pepper_b64 | openssl base64 -d -A >"$stage/pepper"
else
  : >"$stage/openai_api_key"
  openssl rand 32 >"$stage/kek_keyfile"
  openssl rand -hex 32 | tr -d '\n' >"$stage/db_password"
  openssl rand -hex 32 | tr -d '\n' >"$stage/proxy_password"
  openssl rand 32 >"$stage/pepper"
fi

for f in kek_keyfile pepper; do
  if [[ "$(wc -c <"$stage/$f" | tr -d ' ')" != 32 ]]; then
    echo "render_secrets: $f must be exactly 32 bytes" >&2
    exit 1
  fi
done
for f in db_password proxy_password; do
  if [[ ! -s "$stage/$f" ]] || LC_ALL=C grep -q '[^A-Za-z0-9._~-]' "$stage/$f"; then
    echo "render_secrets: $f must be non-empty and use only [A-Za-z0-9._~-]" >&2
    exit 1
  fi
done

{
  printf 'backend:'
  cat "$stage/proxy_password"
} >"$stage/egress_proxy_auth"
htpasswd -niB -C 10 backend <"$stage/proxy_password" | tr -d '\r' | sed '/^$/d' >"$stage/egress_proxy_passwd"
if ! grep -Eq "^backend:[\$]2[aby][\$]10[\$]" "$stage/egress_proxy_passwd"; then
  echo "render_secrets: htpasswd did not produce a bcrypt line" >&2
  exit 1
fi
rm -f "$stage/proxy_password"

for n in "${names[@]}"; do
  pf_secret_finish "$stage/$n"
  mv "$stage/$n" "$dir/$n"
done
echo "render_secrets: wrote ${#names[@]} files to $dir (values not shown)"
