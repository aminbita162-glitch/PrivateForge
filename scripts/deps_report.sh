#!/usr/bin/env bash
# Dependency and license report (Phase 17 D7, D10): every locked package with its license, packages
# with a license outside of R-071, and newer releases. Writes .cache/ci/deps-report.md.
# A license that is neither allowed nor explained in docs/DEPENDENCIES.md is an error; a newer
# release is only information.
# Usage: scripts/deps_report.sh [--offline]   (needs scripts/backend.sh install)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

work=.cache/ci/deps
rm -rf "$work"
mkdir -p "$work"
if [[ "${1:-}" != --offline ]]; then
  pf_container python bridge backend /work/.cache/ci/tools/bin/uv pip list --outdated \
    --format json --python /work/.cache/ci/venv/bin/python >"$work/python.json"
  # npm ends with 1 when something is outdated.
  pf_container node bridge frontend npm outdated --json >"$work/npm.json" || true
fi
pf_container python none . /work/.cache/ci/venv/bin/python scripts/deps_report.py "$work"
cp "$work/report.md" .cache/ci/deps-report.md
