#!/usr/bin/env bash
# Trivy filesystem vulnerability scan (pinned container): HIGH and CRITICAL fail.
# Scans the committed manifests and lockfiles; build output and caches are skipped.
# Waivers are only allowed through docs/WAIVERS.md (initially empty).
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
image="$(pf_image trivy)"

docker run --rm -v "$root:/work:ro" -e TRIVY_CACHE_DIR=/tmp/trivy-cache "$image" \
  fs --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --no-progress \
  --skip-dirs /work/.cache --skip-dirs /work/frontend/node_modules \
  --skip-dirs /work/frontend/dist /work
echo "PASS: trivy fs (HIGH/CRITICAL)"
