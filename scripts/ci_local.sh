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

# Same environment as the CI workflow (R-052f; job "net": PF_VPN_BIND_IP, PF_VPN_IFACE).
export LC_ALL=C.UTF-8 TZ=UTC
export PF_VPN_BIND_IP=127.0.0.1 PF_VPN_IFACE=lo

# One line per step, for the report of all gates (scripts/check_all.sh).
export PF_CI_RESULTS="${PF_CI_RESULTS:-$tmp/results}"
: >"$PF_CI_RESULTS"

failed=()
run_step() {
  local id="$1"
  shift
  echo "==> [$id] $*"
  if "$@"; then
    echo "<== [$id] PASS"
    printf '%s\tPASS\n' "$id" >>"$PF_CI_RESULTS"
  else
    echo "<== [$id] FAIL"
    printf '%s\tFAIL\n' "$id" >>"$PF_CI_RESULTS"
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
run_step toolchain-pins scripts/check_toolchain_pins.sh
run_step selftest tests/hygiene/test_checks.sh
run_step shellcheck scripts/run_shellcheck.sh
run_step actionlint scripts/run_actionlint.sh
run_step gitleaks scripts/run_gitleaks.sh --history
run_step semgrep scripts/run_semgrep.sh
run_step docs scripts/check_docs.sh

# job: backend
run_step backend-install scripts/backend.sh install
run_step backend-models scripts/fetch_models.sh
run_step backend-lint scripts/backend.sh lint
run_step backend-typecheck scripts/backend.sh typecheck
run_step bandit scripts/backend.sh bandit
run_step fuzz scripts/fuzz.sh smoke
run_step backend-openapi scripts/gen_client.sh --check
run_step backend-test scripts/backend.sh test
run_step backend-coverage scripts/backend.sh coverage
run_step backend-redact-eval scripts/backend.sh redact-eval
run_step backend-locks scripts/verify_locks.sh
run_step backend-wheels scripts/verify_wheels.sh

# job: frontend
run_step frontend-install scripts/verify_npm_lock.sh
run_step frontend-lint scripts/frontend.sh lint
run_step frontend-typecheck scripts/frontend.sh typecheck
run_step frontend-test scripts/frontend.sh test
run_step frontend-build scripts/frontend.sh build
run_step frontend-dist-csp scripts/frontend.sh dist-csp
run_step frontend-bundle-storage scripts/frontend.sh bundle-test

# job: deps-audit
run_step pip-audit scripts/backend.sh audit
run_step npm-audit scripts/frontend.sh audit
run_step action-pins scripts/check_action_pins.sh
run_step trivy scripts/run_trivy.sh
run_step verify-images scripts/verify_images.sh

# job: net (steps after a failure still run so the stack is always torn down)
run_step net-tools scripts/net.sh tools
run_step net-infra-selftest tests/infra/test_scripts.sh
run_step net-frontend-install scripts/frontend.sh install
run_step net-frontend-build scripts/frontend.sh build
run_step net-backend-install scripts/backend.sh install
run_step net-compose-lint scripts/net.sh lint
run_step net-up scripts/net.sh up
run_step net-voice scripts/net.sh voice
run_step net-nft scripts/net.sh nft
run_step net-egress scripts/net.sh egress
run_step net-smoke scripts/net.sh smoke
run_step net-observe scripts/net.sh observe
run_step net-db scripts/net.sh db
run_step net-ocr scripts/ocr_eval.sh --every 5
run_step net-load scripts/load.sh ci
run_step net-canary scripts/canary_scan.sh
run_step net-hardening scripts/check_hardening.sh
run_step net-logs scripts/net.sh logs
run_step net-down scripts/net.sh down

# job: e2e
run_step e2e-frontend-install scripts/frontend.sh install
run_step e2e-frontend-build scripts/frontend.sh build
run_step e2e-tools scripts/net.sh tools
run_step e2e-up scripts/e2e.sh up
run_step e2e-bootstrap scripts/e2e.sh bootstrap
run_step e2e-test scripts/e2e.sh test
run_step e2e-scan scripts/e2e.sh scan
run_step e2e-zap scripts/e2e.sh zap
run_step e2e-down scripts/e2e.sh down

# job: local-only
run_step local-only-tools scripts/net.sh tools
run_step local-only-capture scripts/net.sh local-only

# job: restore-drill
run_step restore-drill-tools scripts/net.sh tools
run_step restore-drill-test scripts/net.sh restore-drill

# job: chaos
run_step chaos-tools scripts/net.sh tools
run_step chaos-suite scripts/net.sh chaos

# job: supply-chain
run_step supply-chain-build scripts/nightly_images.sh core
run_step supply-chain-trivy scripts/run_trivy.sh images pf-backend pf-worker pf-egress-gateway pf-unbound
run_step supply-chain-prepare scripts/attest.sh prepare core
run_step supply-chain-grype scripts/attest.sh report --fixable
run_step supply-chain-deploy-test tests/infra/deploy_test.sh

# job: release-gate
run_step release-gate scripts/check_all.sh --collect

if [[ ${#failed[@]} -ne 0 ]]; then
  echo "ci_local: FAIL (${failed[*]})"
  exit 1
fi
echo "ci_local: ALL GREEN"
