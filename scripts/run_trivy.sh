#!/usr/bin/env bash
# Trivy scans (pinned container). Waivers are only allowed through docs/WAIVERS.md.
#   fs       committed manifests and lockfiles: HIGH and CRITICAL fail (default)
#   images   the built images named after it: HIGH and CRITICAL with a fix fail, and so does any
#            secret inside of an image. Findings without a fix stop scripts/deploy.sh until the
#            owner has decided (docs/WAIVERS.md); a build cannot remove them.
# Usage: scripts/run_trivy.sh [fs | images IMAGE...]
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
image="$(pf_image trivy)"

# shellcheck source=scripts/lib/waivers.sh
source "$root/scripts/lib/waivers.sh"

if [[ "${1:-fs}" == images ]]; then
  shift
  if [[ $# -eq 0 ]]; then
    echo "usage: $0 images IMAGE..." >&2
    exit 2
  fi
  work="$(mktemp -d "${TMPDIR:-/tmp}/pf-trivy.XXXXXX")"
  trap 'rm -rf "$work"' EXIT
  mkdir -p .cache/trivy
  waivers="$(pf_waivers trivy)"
  printf '%s\n' "$waivers" >"$work/ignore"
  chmod 0755 "$work"
  for name in "$@"; do
    if [[ "$name" != *:* ]]; then name="$name:local"; fi
    docker save --output "$work/image.tar" "$name"
    chmod 0644 "$work/image.tar"
    docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e TRIVY_CACHE_DIR=/cache \
      -v "$root/.cache/trivy:/cache" -v "$work:/scan" -e TMPDIR=/scan "$image" image \
      --input /scan/image.tar --scanners vuln,secret --severity HIGH,CRITICAL --ignore-unfixed \
      --ignorefile /scan/ignore --exit-code 1 --no-progress
    echo "PASS: trivy image $name (HIGH/CRITICAL with a fix, secrets)"
  done
  exit 0
fi
docker run --rm -v "$root:/work:ro" -e TRIVY_CACHE_DIR=/tmp/trivy-cache "$image" \
  fs --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --no-progress \
  --skip-dirs /work/.cache --skip-dirs /work/frontend/node_modules \
  --skip-dirs /work/frontend/dist /work
echo "PASS: trivy fs (HIGH/CRITICAL)"
