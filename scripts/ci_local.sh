#!/usr/bin/env bash
# Local mirror of .github/workflows/ci.yml (R-050). Runs every CI job step in a
# FRESH clone of the current commit (R-051) so untracked or ignored files, lost
# +x bits and missing lockfiles are detected before pushing.
# Every "run_step <id> <command>" line must match a CI step "# parity:<id>"
# (enforced by scripts/check_workflow_parity.sh).
set -euo pipefail
src="$(git rev-parse --show-toplevel)"
cd "$src"

if [[ -n "$(git status --porcelain)" ]]; then
  echo "WARNING: uncommitted changes are NOT part of this run (fresh clone of HEAD)" >&2
fi
rev="$(git rev-parse HEAD)"

tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-ci.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
git clone --quiet --no-local "$src" "$tmp/repo"
cd "$tmp/repo"
git checkout --quiet --detach "$rev"

# Same environment as the CI workflow (R-052f).
export LC_ALL=C.UTF-8 TZ=UTC

failed=()
run_step() {
  local id="$1"
  shift
  echo "==> [$id] $*"
  if "$@"; then
    echo "<== [$id] PASS"
  else
    echo "<== [$id] FAIL"
    failed+=("$id")
  fi
}

echo "ci_local: commit $rev in fresh clone"

# job: hygiene
run_step traces scripts/check_traces.sh
run_step case-collisions scripts/check_case_collisions.sh
run_step modes scripts/check_modes.sh
run_step line-endings scripts/check_line_endings.sh
run_step parity scripts/check_workflow_parity.sh
run_step selftest tests/hygiene/test_checks.sh
run_step shellcheck scripts/run_shellcheck.sh
run_step actionlint scripts/run_actionlint.sh
run_step gitleaks scripts/run_gitleaks.sh --history

if [[ ${#failed[@]} -ne 0 ]]; then
  echo "ci_local: FAIL (${failed[*]})"
  exit 1
fi
echo "ci_local: ALL GREEN"
