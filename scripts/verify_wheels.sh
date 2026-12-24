#!/usr/bin/env bash
# R-052a: every locked package must have a locked wheel for CPython 3.12 on
# manylinux x86_64 AND aarch64, or be pure Python. sdists are not accepted.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

if [[ ! -x .cache/ci/tools/bin/python ]]; then
  scripts/backend.sh install-tools
fi
pf_container python bridge backend /work/.cache/ci/tools/bin/python \
  /work/scripts/lib/verify_wheels.py requirements.txt requirements-dev.txt requirements-tools.txt \
  ../infra/voice/requirements-stt.txt ../infra/voice/requirements-tts.txt
