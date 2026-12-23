#!/usr/bin/env bash
# Mutation testing of the privacy package with the pinned mutmut (ADD-19).
# Works on a copy under .cache/ci/mutation and fails below the score of scripts/mutation.py.
# Takes many minutes: nightly workflow, required from Phase 17; not part of ci_local.sh.
# test_pool.py is left out: its worker processes do not see the mutants.
# Usage: scripts/mutation.sh   (needs scripts/backend.sh install)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

scripts/fetch_models.sh en_core_web_md
work=.cache/ci/mutation
rm -rf "$work"
mkdir -p "$work/backend/.cache"
cp -R backend/app backend/tests backend/pyproject.toml "$work/backend/"
cp -R .cache/models "$work/backend/.cache/models"
cat >>"$work/backend/pyproject.toml" <<'TOML'

[tool.mutmut]
source_paths = ["app"]
only_mutate = ["app/services/privacy/*"]
also_copy = ["app", "tests"]
pytest_add_cli_args = ["-p", "no:randomly"]
pytest_add_cli_args_test_selection = ["tests/privacy", "--ignore=tests/privacy/test_pool.py"]
TOML

pf_container python none "$work/backend" bash -uo pipefail -c "
  export PATH=/work/.cache/ci/venv/bin:\$PATH
  mutmut run >mutmut.log 2>&1 || tail -n 40 mutmut.log
  mutmut export-cicd-stats
  mutmut results >survivors.txt
  python /work/scripts/mutation.py mutants/mutmut-cicd-stats.json"
