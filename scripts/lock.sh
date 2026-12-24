#!/usr/bin/env bash
# Regenerates the hashed Python lockfiles deterministically (R-056, R-070):
#   backend/requirements.txt        <- backend/requirements.in
#   backend/requirements-dev.txt    <- backend/requirements-dev.in (constrained by requirements.txt)
#   backend/requirements-tools.txt  <- backend/requirements-tools.in
#   infra/voice/requirements-stt.txt, requirements-tts.txt  <- the .in files beside them
# Resolution is universal (all platforms), Python 3.12, and only considers files
# uploaded before LOCK_CUTOFF, so the same inputs always give the same output.
# Bump LOCK_CUTOFF deliberately when upgrading dependencies (>= 14 days old rule).
# Usage: scripts/lock.sh [output-dir relative to repo root]
#        default: backend and infra/voice; a given directory gets all five files
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

LOCK_CUTOFF="2026-12-05T00:00:00Z"
out="${1:-backend}"
case "$out" in
  /* | *..*)
    echo "output dir must be relative to the repository root" >&2
    exit 2
    ;;
esac
voice="$out"
[[ "$out" == backend ]] && voice=infra/voice
mkdir -p "$out"

if [[ ! -x .cache/ci/tools/bin/uv ]]; then
  scripts/backend.sh install-tools
fi

pf_container python bridge backend bash -euo pipefail -c "
  compile() {
    /work/.cache/ci/tools/bin/uv pip compile --quiet --universal --python-version 3.12 \
      --generate-hashes --exclude-newer '$LOCK_CUTOFF' \
      --default-index https://pypi.org/simple \
      --custom-compile-command scripts/lock.sh \"\$@\"
  }
  compile -o /work/$out/requirements.txt requirements.in
  compile -o /work/$out/requirements-dev.txt requirements-dev.in
  compile -o /work/$out/requirements-tools.txt requirements-tools.in
  cd /work/infra/voice
  compile -o /work/$voice/requirements-stt.txt requirements-stt.in
  compile -o /work/$voice/requirements-tts.txt requirements-tts.in"
echo "lock: wrote $out/requirements.txt, requirements-dev.txt, requirements-tools.txt,"
echo "      $voice/requirements-stt.txt, requirements-tts.txt"
