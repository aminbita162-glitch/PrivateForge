#!/usr/bin/env bash
# Toolchain pin consistency (R-052d): .python-version and .nvmrc must match the
# pinned toolchain images in infra/IMAGES.lock, frontend engines and
# backend requires-python.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail=0
py="$(tr -d '[:space:]' <.python-version)"
node="$(tr -d '[:space:]' <.nvmrc)"
py_tag="$(awk '$1 == "python" { print $2 }' infra/IMAGES.lock)"
node_tag="$(awk '$1 == "node" { print $2 }' infra/IMAGES.lock)"

if [[ "$py_tag" != "python:$py-"* ]]; then
  echo "FAIL: python image tag '$py_tag' does not match .python-version $py" >&2
  fail=1
fi
if [[ "$node_tag" != "node:$node-"* ]]; then
  echo "FAIL: node image tag '$node_tag' does not match .nvmrc $node" >&2
  fail=1
fi
if [[ -f frontend/package.json ]] &&
  ! grep -Eq "^    \"node\": \"$node\"\$" frontend/package.json; then
  echo "FAIL: frontend/package.json engines.node does not equal .nvmrc $node" >&2
  fail=1
fi
minor="${py%.*}"
if [[ -f backend/pyproject.toml ]] &&
  ! grep -Fxq "requires-python = \"==$minor.*\"" backend/pyproject.toml; then
  echo "FAIL: backend/pyproject.toml requires-python does not match $minor" >&2
  fail=1
fi

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "PASS: toolchain pins consistent (python $py, node $node)"
