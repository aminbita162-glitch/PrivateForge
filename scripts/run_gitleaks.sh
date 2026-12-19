#!/usr/bin/env bash
# Runs the pinned gitleaks container (GX5).
# Usage: run_gitleaks.sh [--history|--staged]   (default --history = all refs)
# Findings are redacted; secret values are never printed (R-013).
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
image="$(pf_image gitleaks)"

mode="${1:---history}"
case "$mode" in
  --history) args=(git --log-opts=--all) ;;
  --staged) args=(git --pre-commit --staged) ;;
  *)
    echo "usage: $0 [--history|--staged]" >&2
    exit 2
    ;;
esac

docker run --rm --network none -v "$root:/repo:ro" \
  -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/repo \
  "$image" "${args[@]}" --config /repo/.gitleaks.toml --redact --no-banner --exit-code 1 /repo
echo "PASS: gitleaks (${mode#--})"
