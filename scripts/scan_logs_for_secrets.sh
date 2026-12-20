#!/usr/bin/env bash
# Fails if any file in <logdir> contains a rendered secret value or a derived form
# (proxy Basic credential, bcrypt line, hex of the binary keys). Values are passed
# to grep through a file descriptor, never as arguments, and are never printed.
# Usage: scripts/scan_logs_for_secrets.sh <logdir> <secretsdir>
set -euo pipefail
logdir="$1"
secrets="$2"
patterns="$(mktemp "${TMPDIR:-/tmp}/pf-scan.XXXXXX")"
trap 'rm -f "$patterns"' EXIT
chmod 0600 "$patterns"
{
  for f in db_password egress_proxy_auth egress_proxy_passwd openai_api_key; do
    if [[ -s "$secrets/$f" ]]; then
      cat "$secrets/$f"
      echo
    fi
  done
  if [[ -s "$secrets/egress_proxy_auth" ]]; then
    cut -d: -f2- "$secrets/egress_proxy_auth"
    echo
    openssl base64 -A <"$secrets/egress_proxy_auth"
    echo
  fi
  for f in kek_keyfile pepper; do
    if [[ -s "$secrets/$f" ]]; then
      od -An -tx1 -v "$secrets/$f" | tr -d ' \n'
      echo
      openssl base64 -A <"$secrets/$f"
      echo
    fi
  done
} | sed '/^$/d' >"$patterns"
if [[ ! -s "$patterns" ]]; then
  echo "FAIL: no secret values found to scan for" >&2
  exit 1
fi
hits="$(grep -rlF -f "$patterns" "$logdir" || true)"
if [[ -n "$hits" ]]; then
  echo "FAIL: secret material found in: $(tr '\n' ' ' <<<"$hits")" >&2
  exit 1
fi
echo "PASS: $(find "$logdir" -type f | wc -l | tr -d ' ') log files contain no secret material"
