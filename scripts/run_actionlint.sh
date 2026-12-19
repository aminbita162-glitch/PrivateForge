#!/usr/bin/env bash
# Runs the pinned actionlint container (GX4) over .github/workflows.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
image="$(pf_image actionlint)"

docker run --rm --network none -v "$root:/repo:ro" -w /repo "$image" -no-color
echo "PASS: actionlint"
