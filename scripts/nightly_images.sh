#!/usr/bin/env bash
# Images for the jobs of nightly.yml. The builds download files with pinned checksums; a source
# that answers with an error page fails that check, so build_images tries again (lib/stack.sh).
# Usage: scripts/nightly_images.sh worker|voice
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

case "${1:-}" in
  worker) build_images docker build --target worker --tag pf-worker:local backend ;;
  voice) build_images docker compose --profile voice build stt tts ;;
  *)
    echo "usage: $0 worker|voice" >&2
    exit 2
    ;;
esac
