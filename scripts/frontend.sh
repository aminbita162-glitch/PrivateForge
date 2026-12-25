#!/usr/bin/env bash
# Frontend toolchain steps, all inside the pinned node container (infra/IMAGES.lock).
# Network is enabled only for steps that need the npm registry.
# Usage: scripts/frontend.sh install|lint|typecheck|test|build|dist-csp|audit
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

cmd="${1:-}"
case "$cmd" in
  install) pf_container node bridge frontend npm ci --no-audit ;;
  lint) pf_container node none frontend npm run --silent lint ;;
  typecheck) pf_container node none frontend npm run --silent typecheck ;;
  test) pf_container node none frontend npm run --silent test -- --coverage ;;
  build) pf_container node none frontend npm run --silent build ;;
  dist-csp) pf_container node none frontend node /work/scripts/check_dist_csp.mjs dist ;;
  bundle-test)
    pf_container node none frontend node /work/scripts/check_bundle_storage.mjs dist
    pf_container node none frontend node /work/scripts/check_bundle_speech.mjs dist
    ;;
  audit) pf_container node bridge frontend npm audit --omit=dev --audit-level=high ;;
  *)
    echo "usage: $0 install|lint|typecheck|test|build|dist-csp|bundle-test|audit" >&2
    exit 2
    ;;
esac
