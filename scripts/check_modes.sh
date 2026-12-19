#!/usr/bin/env bash
# Every tracked shell script (*.sh and scripts/git-hooks/*) must be committed
# with mode 100755 and contain LF line endings only (R-044, red-risk b/c).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail=0
checked=0
while IFS= read -r -d '' entry; do
  meta="${entry%%$'\t'*}"
  path="${entry#*$'\t'}"
  mode="${meta%% *}"
  case "$path" in
    *.sh | scripts/git-hooks/*) ;;
    *) continue ;;
  esac
  checked=$((checked + 1))
  if [[ "$mode" != "100755" ]]; then
    echo "FAIL: $path has mode $mode (expected 100755)" >&2
    fail=1
  fi
  if LC_ALL=C grep -q $'\r' < <(git cat-file -p ":$path"); then
    echo "FAIL: $path contains CR characters" >&2
    fail=1
  fi
done < <(git ls-files -s -z)

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "PASS: $checked shell scripts executable and LF-only"
