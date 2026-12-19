#!/usr/bin/env bash
# Detects tracked paths (files or directories) that collide on a
# case-insensitive filesystem (R-045, GX2).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

collisions="$(git ls-files -z | tr '\0' '\n' |
  awk -F/ '{ p = ""; for (i = 1; i <= NF; i++) { p = (i == 1 ? $i : p "/" $i); print p } }' |
  sort -u |
  awk '{ print tolower($0) "\t" $0 }' |
  LC_ALL=C sort |
  awk -F'\t' '$1 == prev { print prevorig " <-> " $2 } { prev = $1; prevorig = $2 }')"

if [[ -n "$collisions" ]]; then
  echo "FAIL: case-insensitive path collisions:" >&2
  printf '%s\n' "$collisions" >&2
  exit 1
fi
echo "PASS: no case-insensitive path collisions"
