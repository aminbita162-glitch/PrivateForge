#!/usr/bin/env bash
# Backend toolchain steps, all inside the pinned python container (infra/IMAGES.lock).
# Virtual environments live in .cache/ci/ (gitignored build output).
# Network is enabled only for steps that need the package index.
# Usage: scripts/backend.sh install-tools|install|lint|typecheck|bandit|test|coverage|redact-eval|audit
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"
# shellcheck source=scripts/lib/waivers.sh
source "$root/scripts/lib/waivers.sh"

tools=/work/.cache/ci/tools
venv=/work/.cache/ci/venv

install_tools() {
  rm -rf .cache/ci/tools
  mkdir -p .cache/ci
  pf_container python bridge backend bash -euo pipefail -c "
    python -m venv $tools
    $tools/bin/python -m pip install --quiet --no-deps --require-hashes \
      --only-binary=:all: --no-cache-dir -r requirements-tools.txt"
}

ensure_tools() {
  if [[ ! -x .cache/ci/tools/bin/uv ]]; then
    install_tools
  fi
}

cmd="${1:-}"
case "$cmd" in
  install-tools)
    install_tools
    ;;
  install)
    ensure_tools
    rm -rf .cache/ci/venv
    pf_container python bridge backend bash -euo pipefail -c "
      python -m venv --without-pip $venv
      $tools/bin/uv pip sync --quiet --python $venv/bin/python --require-hashes \
        --no-build --strict requirements-dev.txt"
    ;;
  lint)
    pf_container python none backend bash -euo pipefail -c "
      $venv/bin/ruff check --config pyproject.toml . ../infra ../scripts ../tests
      $venv/bin/ruff format --config pyproject.toml --check . ../infra ../scripts ../tests"
    ;;
  typecheck)
    pf_container python none backend "$venv/bin/mypy"
    ;;
  bandit)
    # Medium and high findings. The rules "S" of ruff are the same ones and cover the low ones.
    ensure_tools
    pf_container python none . "$tools/bin/bandit" --quiet --recursive --severity-level medium \
      backend/app backend/alembic infra scripts
    echo "PASS: bandit"
    ;;
  test)
    pf_container python none backend env COVERAGE_FILE=/tmp/.coverage \
      "$venv/bin/python" -m pytest --cov --cov-report=term-missing \
      --cov-report=json:/work/.cache/ci/coverage.json
    ;;
  coverage)
    pf_container python none backend "$venv/bin/python" /work/scripts/check_coverage.py \
      --mode enforce /work/.cache/ci/coverage.json
    ;;
  redact-eval)
    scripts/fetch_models.sh en_core_web_md
    rm -rf .cache/ci/corpora
    pf_container python none backend bash -euo pipefail -c "
      $venv/bin/python /work/tests/corpora/generate.py /work/.cache/ci/corpora
      $venv/bin/python -m app.cli.main redact-eval --corpora /work/.cache/ci/corpora \\
        --model /work/.cache/models/en_core_web_md --baseline /work/tests/corpora/baseline.json \\
        --report /work/.cache/ci/redact-eval.json"
    ;;
  audit)
    waivers="$(pf_waivers pip-audit)"
    ensure_tools
    audit=("$tools/bin/pip-audit" --strict --require-hashes --disable-pip --progress-spinner off)
    while IFS= read -r advisory; do
      if [[ -n "$advisory" ]]; then
        echo "waived until its expiry date (docs/WAIVERS.md): $advisory"
        audit+=(--ignore-vuln "$advisory")
      fi
    done <<<"$waivers"
    pf_container python bridge backend "${audit[@]}" \
      -r requirements.txt -r requirements-dev.txt -r requirements-tools.txt
    # The voice services have environments of their own; one call takes a package only once.
    for lock in requirements-stt.txt requirements-tts.txt; do
      pf_container python bridge infra/voice "${audit[@]}" -r "$lock"
    done
    ;;
  *)
    echo "usage: $0 install-tools|install|lint|typecheck|bandit|test|coverage|redact-eval|audit" >&2
    exit 2
    ;;
esac
