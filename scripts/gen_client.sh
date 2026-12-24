#!/usr/bin/env bash
# Generated TypeScript client from the backend OpenAPI schema (ADD-17).
# Regenerates frontend/src/lib/api/openapi.json from the backend application and
# frontend/src/lib/api/schema.ts from that document; both are committed, so
# `scripts/gen_client.sh --check` is the CI drift gate.
# Usage: scripts/gen_client.sh [--check]
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

venv=/work/.cache/ci/venv
api_dir="$root/frontend/src/lib/api"
check=0
[[ "${1:-}" == "--check" ]] && check=1
if [[ $# -gt 1 || ( $# -eq 1 && $check -eq 0 ) ]]; then
  echo "usage: $0 [--check]" >&2
  exit 2
fi

# On macOS the link of the interpreter points into the container and leads nowhere on the host.
if [[ ! -x "$root/.cache/ci/venv/bin/python" && ! -L "$root/.cache/ci/venv/bin/python" ]]; then
  scripts/backend.sh install
fi
mkdir -p "$api_dir"

# The backend logs to the stream passed to create_app; stdout stays JSON only.
export_openapi() {
  pf_container python none backend "$venv/bin/python" \
    -c 'import json,sys; from app.main import create_app; print(json.dumps(create_app(log_stream=sys.stderr).openapi(), sort_keys=True, indent=2))' \
    2>/dev/null
}

if [[ $check -eq 1 ]]; then
  new="$(export_openapi)"
  if ! printf '%s\n' "$new" | diff -u "$api_dir/openapi.json" - >/dev/null 2>&1; then
    echo "FAIL: frontend/src/lib/api/openapi.json is stale; run scripts/gen_client.sh" >&2
    exit 1
  fi
  pf_container python none . "$venv/bin/python" /work/scripts/gen_client.py --check
else
  export_openapi >"$api_dir/openapi.json"
  pf_container python none . "$venv/bin/python" /work/scripts/gen_client.py
  echo "generated: frontend/src/lib/api/openapi.json, frontend/src/lib/api/schema.ts"
fi