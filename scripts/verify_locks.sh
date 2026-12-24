#!/usr/bin/env bash
# Lock drift gate (R-056): direct requirements are exact pins, and regenerating the
# lockfiles with scripts/lock.sh into a temp dir reproduces the committed files.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

fail=0
for in_file in backend/requirements.in backend/requirements-dev.in backend/requirements-tools.in \
  infra/voice/requirements-stt.in infra/voice/requirements-tts.in; do
  while IFS= read -r line; do
    case "$line" in
      '' | '#'* | '-r '* | '-c '*) continue ;;
    esac
    if [[ ! "$line" =~ ^[A-Za-z0-9._-]+==[A-Za-z0-9.]+$ ]]; then
      echo "FAIL: $in_file: not an exact pin: $line" >&2
      fail=1
    fi
  done <"$in_file"
done

out=".cache/ci/lock-verify"
rm -rf "$out"
scripts/lock.sh "$out" >/dev/null
for file in backend/requirements.txt backend/requirements-dev.txt backend/requirements-tools.txt \
  infra/voice/requirements-stt.txt infra/voice/requirements-tts.txt; do
  if ! diff -u "$file" "$out/$(basename "$file")"; then
    echo "FAIL: $file is out of sync; run scripts/lock.sh" >&2
    fail=1
  fi
done

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "PASS: lockfiles in sync and direct pins exact"
