#!/usr/bin/env bash
# Static analysis with the rules of infra/semgrep (Phase 17 D1): Python, TypeScript, images and
# compose files, generic secrets. The container has no network, so no rule is ever downloaded.
# First every rule must find its example (controls.json), then the repository must be clean.
# What is not read: .semgrepignore.
# Usage: scripts/run_semgrep.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

work=.cache/ci/semgrep
rm -rf "$work"
mkdir -p "$work/examples"
semgrep() { # semgrep <directory in the container> <arguments>
  local directory="$1"
  shift
  docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -e SEMGREP_SEND_METRICS=off -e SEMGREP_ENABLE_VERSION_CHECK=0 \
    -v "$root:/work:ro" -v "$root/$work:/results" -w "$directory" "$(pf_image semgrep)" \
    semgrep scan --metrics=off --disable-version-check --no-git-ignore --quiet \
    --config /work/infra/semgrep/python.yaml --config /work/infra/semgrep/typescript.yaml \
    --config /work/infra/semgrep/docker.yaml --config /work/infra/semgrep/secrets.yaml "$@"
}

pf_container python none . python scripts/semgrep_controls.py write "/work/$work/examples"
semgrep /results/examples --json --output /results/controls.json .
pf_container python none . python scripts/semgrep_controls.py check "/work/$work/controls.json"
semgrep /work --error --strict .
echo "PASS: semgrep"
