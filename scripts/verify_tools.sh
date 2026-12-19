#!/usr/bin/env bash
# Prints the versions of the development tools and fails if a required tool is
# missing or if a pinned version differs (.nvmrc, .python-version, shellcheck
# image tag in infra/IMAGES.lock).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail=0
show() {
  local name="$1"
  shift
  if command -v "$1" >/dev/null 2>&1; then
    printf '%-15s %s\n' "$name" "$("$@" 2>&1 | head -n 1)"
  else
    printf '%-15s MISSING\n' "$name"
    fail=1
  fi
}

show git git --version
show docker docker --version
show docker-compose docker compose version
show node node --version
show npm npm --version
show uv uv --version
show gh gh --version
show jq jq --version
show age age --version
show sops sops --version

want_node="v$(tr -d '[:space:]' <.nvmrc)"
have_node="$(node --version 2>/dev/null || echo none)"
if [[ "$have_node" != "$want_node" ]]; then
  echo "PIN MISMATCH: node $have_node (want $want_node from .nvmrc)"
  fail=1
fi

want_py="$(tr -d '[:space:]' <.python-version)"
have_py="none"
if command -v python3.12 >/dev/null 2>&1; then
  have_py="$(python3.12 -c 'import platform; print(platform.python_version())')"
fi
if [[ "$have_py" != "$want_py" ]]; then
  echo "PIN MISMATCH: python3.12 $have_py (want $want_py from .python-version)"
  fail=1
fi

want_sc="$(awk '$1 == "shellcheck" { split($2, a, ":v"); print a[2] }' infra/IMAGES.lock)"
have_sc="$(shellcheck --version 2>/dev/null | awk '/^version:/ { print $2 }' || true)"
printf '%-15s %s\n' shellcheck "${have_sc:-MISSING}"
if [[ "$have_sc" != "$want_sc" ]]; then
  echo "PIN MISMATCH: shellcheck ${have_sc:-none} (want $want_sc from infra/IMAGES.lock)"
  fail=1
fi

if [[ "$fail" -ne 0 ]]; then
  echo "verify_tools: FAIL"
  exit 1
fi
echo "verify_tools: PASS"
