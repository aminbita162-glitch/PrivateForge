#!/usr/bin/env bash
# Fails if any tracked text file has CRLF or mixed line endings in the index
# or in the working tree (R-044).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

bad="$(git ls-files --eol |
  awk '$1 ~ /^i\/(crlf|mixed)$/ || $2 ~ /^w\/(crlf|mixed)$/ { print }')"

if [[ -n "$bad" ]]; then
  echo "FAIL: files with CRLF or mixed line endings:" >&2
  printf '%s\n' "$bad" >&2
  exit 1
fi
echo "PASS: all tracked text files use LF"
