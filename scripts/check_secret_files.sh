#!/usr/bin/env bash
# V4 (docs/verify.md, owner definition): scripts/render_secrets.sh creates the
# secret files with correct ownership and permissions (group 10100, mode 0440).
# Checks the live run/secrets tree of a started stack (CI job net, Linux).
# On Linux both the group and the mode are asserted; on macOS Docker Desktop
# ownership is not enforced the same way (C1.5 documented DEV relaxation), so
# only the mode is asserted and the group check reports SKIP-DEV.
# Usage: scripts/check_secret_files.sh [--dir <dir>]
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
source_dir="$root/run/secrets"
gid=10100

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir)
      source_dir="$2"
      shift 2
      ;;
    *)
      echo "usage: $0 [--dir <dir>]" >&2
      exit 2
      ;;
  esac
done
if [[ ! -d "$source_dir" ]]; then
  echo "check_secret_files: $source_dir missing (render secrets first)" >&2
  exit 1
fi

mode_of() {
  if [[ "$(uname -s)" == Linux ]]; then stat -c '%a' "$1"; else stat -f '%Lp' "$1"; fi
}
group_of() {
  if [[ "$(uname -s)" == Linux ]]; then stat -c '%g' "$1"; else stat -f '%g' "$1"; fi
}

fails=0
count=0
for file in "$source_dir"/*; do
  [[ -f "$file" ]] || continue
  name="$(basename "$file")"
  count=$((count + 1))
  mode="$(mode_of "$file")"
  if [[ "$mode" != 440 ]]; then
    echo "FAIL: $name: mode $mode, want 0440" >&2
    fails=$((fails + 1))
    continue
  fi
  if [[ "$(uname -s)" == Linux ]]; then
    if [[ "$(group_of "$file")" != "$gid" ]]; then
      echo "FAIL: $name: group $(group_of "$file"), want $gid" >&2
      fails=$((fails + 1))
      continue
    fi
    echo "PASS: $name: group $gid mode 0440"
  else
    echo "PASS: $name: mode 0440 (group check SKIP-DEV on $(uname -s), C1.5 DEV relaxation)"
  fi
done

if [[ $count -eq 0 ]]; then
  echo "check_secret_files: no files in $source_dir" >&2
  exit 1
fi
if [[ $fails -ne 0 ]]; then
  echo "check_secret_files: $fails of $count files failed (V4)" >&2
  exit 1
fi
echo "check_secret_files: all $count secret files correct (V4)"
