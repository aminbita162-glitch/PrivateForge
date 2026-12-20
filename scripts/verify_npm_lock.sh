#!/usr/bin/env bash
# npm lock integrity (R-056): npm ci must succeed and must not modify
# frontend/package.json or frontend/package-lock.json.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

scripts/frontend.sh install
if ! git diff --exit-code -- frontend/package.json frontend/package-lock.json; then
  echo "FAIL: npm ci modified the lockfile or package.json" >&2
  exit 1
fi
echo "PASS: npm ci with unchanged lockfile"
