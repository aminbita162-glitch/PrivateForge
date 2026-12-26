#!/usr/bin/env bash
# Fuzzing of the parsers, the redactor and the stream parser of the browser (Phase 17 D1), without
# a network. Atheris has no wheel for arm64: Hypothesis makes the inputs (tests/fuzz).
#   smoke    a few hundred inputs per target, always the same ones (CI)
#   nightly  PF_FUZZ_SECONDS (default 300) per target, new inputs every day; PF_FUZZ_SEED repeats a run
# Usage: scripts/fuzz.sh smoke|nightly
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

case "${1:-}" in
  smoke) seconds=0 seed=0 examples=200 ;;
  nightly) seconds="${PF_FUZZ_SECONDS:-300}" seed="${PF_FUZZ_SEED:-$(date -u +%Y%m%d)}" examples=500 ;;
  *)
    echo "usage: $0 smoke|nightly" >&2
    exit 2
    ;;
esac
if [[ ! "$seconds" =~ ^[0-9]{1,5}$ || ! "$seed" =~ ^[0-9]{1,9}$ ]]; then
  echo "fuzz: PF_FUZZ_SECONDS and PF_FUZZ_SEED must be numbers" >&2
  exit 2
fi
echo "fuzz: seed $seed"
pf_container python none backend env PYTHONPATH=/work/backend /work/.cache/ci/venv/bin/python \
  /work/tests/fuzz/fuzz_parsers.py --examples "$examples" --seconds "$seconds" --seed "$seed"
if [[ "$1" == nightly ]]; then
  # Its smoke test is a part of the frontend tests. Needs scripts/frontend.sh install.
  pf_container node none frontend env "PF_FUZZ_SECONDS=$seconds" "PF_FUZZ_SEED=$seed" \
    npx --no-install vitest run tests/sse-fuzz.test.ts
fi
echo "PASS: fuzz"
