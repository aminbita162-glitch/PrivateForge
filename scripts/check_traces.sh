#!/usr/bin/env bash
# Trace scanner (R-018, GX1): fails if tracked files, staged files, git history
# (messages, identities), ref names or tag messages contain forbidden patterns.
# Usage: check_traces.sh [--all|--staged]   (default --all)
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

# Every alternative contains a bracket expression so this file never matches itself.
PATTERN='c[l]aude|anth[r]opic|c[o]dex|chat[g]pt|c[o]pilot|co-author[e]d-by|ai-gen[e]rated|as an a[i] language model'

mode="${1:---all}"
fail=0

scan_tracked() {
  local hits
  hits="$(git grep -I -i -n -E -e "$PATTERN" -- . || true)"
  if [[ -n "$hits" ]]; then
    echo "FAIL: forbidden trace pattern in tracked files:" >&2
    printf '%s\n' "$hits" | cut -d: -f1,2 >&2
    fail=1
  fi
}

scan_staged() {
  local -a files=()
  local f hits
  while IFS= read -r -d '' f; do
    files+=("$f")
  done < <(git diff --cached --name-only --diff-filter=ACMR -z)
  if [[ ${#files[@]} -eq 0 ]]; then
    return 0
  fi
  hits="$(git grep --cached -I -i -n -E -e "$PATTERN" -- "${files[@]}" || true)"
  if [[ -n "$hits" ]]; then
    echo "FAIL: forbidden trace pattern in staged files:" >&2
    printf '%s\n' "$hits" | cut -d: -f1,2 >&2
    fail=1
  fi
}

scan_history() {
  local hits
  if ! git rev-parse --verify --quiet HEAD >/dev/null; then
    return 0
  fi
  hits="$(git log --all --format='@@commit %H%n%an%n%ae%n%cn%n%ce%n%B' |
    awk -v pat="$PATTERN" '
      /^@@commit / { c = $2; next }
      tolower($0) ~ pat { print c }
    ' | sort -u)"
  if [[ -n "$hits" ]]; then
    echo "FAIL: forbidden trace pattern in commit metadata of:" >&2
    printf '%s\n' "$hits" >&2
    fail=1
  fi
  hits="$(git for-each-ref --format='@@ref %(refname)%0a%(refname)%0a%(if:equals=tag)%(objecttype)%(then)%(contents)%(end)' |
    awk -v pat="$PATTERN" '
      /^@@ref / { r = $2; next }
      tolower($0) ~ pat { print r }
    ' | sort -u)"
  if [[ -n "$hits" ]]; then
    echo "FAIL: forbidden trace pattern in ref names or tag messages of:" >&2
    printf '%s\n' "$hits" >&2
    fail=1
  fi
}

case "$mode" in
  --all)
    scan_tracked
    scan_history
    ;;
  --staged)
    scan_staged
    ;;
  *)
    echo "usage: $0 [--all|--staged]" >&2
    exit 2
    ;;
esac

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "PASS: no trace patterns (${mode#--})"
