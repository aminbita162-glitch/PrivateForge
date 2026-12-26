#!/usr/bin/env bash
# Mutation testing of the privacy and the crypto package with the pinned mutmut (ADD-19, Phase 17 D4).
# Works on a copy under .cache/ci/mutation-<package> and fails below the score of
# scripts/mutation.py: 60 % for privacy, 70 % for crypto.
# Takes many minutes: a required job of the nightly workflow, not part of ci_local.sh.
# privacy leaves test_pool.py out: its worker processes do not see the mutants.
# Usage: scripts/mutation.sh privacy|crypto   (needs scripts/backend.sh install)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

package="${1:-}"
case "$package" in
  privacy) mutate='app/services/privacy/*' selection='"tests/privacy", "--ignore=tests/privacy/test_pool.py"' ;;
  crypto) mutate='app/core/crypto/*' selection='"tests/core/crypto"' ;;
  *)
    echo "usage: $0 privacy|crypto" >&2
    exit 2
    ;;
esac
scripts/fetch_models.sh en_core_web_md
work=".cache/ci/mutation-$package"
rm -rf "$work"
mkdir -p "$work/backend/.cache"
cp -R backend/app backend/tests backend/pyproject.toml "$work/backend/"
cp -R .cache/models "$work/backend/.cache/models"
cat >>"$work/backend/pyproject.toml" <<TOML

[tool.mutmut]
source_paths = ["app"]
only_mutate = ["$mutate"]
also_copy = ["app", "tests"]
pytest_add_cli_args = ["-p", "no:randomly"]
pytest_add_cli_args_test_selection = [$selection]
TOML

pf_container python none "$work/backend" bash -uo pipefail -c "
  export PATH=/work/.cache/ci/venv/bin:\$PATH
  mutmut run >mutmut.log 2>&1 || tail -n 40 mutmut.log
  mutmut export-cicd-stats
  mutmut results >survivors.txt
  python /work/scripts/mutation.py $package mutants/mutmut-cicd-stats.json"
