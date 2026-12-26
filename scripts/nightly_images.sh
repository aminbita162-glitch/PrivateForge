#!/usr/bin/env bash
# Images for the jobs of nightly.yml and for the job supply-chain. The builds download files with pinned checksums; a source
# that answers with an error page fails that check, so build_images tries again (lib/stack.sh).
# Usage: scripts/nightly_images.sh core|worker|voice
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

case "${1:-}" in
  core) PF_VPN_BIND_IP=127.0.0.1 build_images docker compose --profile core build ;;
  worker) build_images docker build --target worker --tag pf-worker:local backend ;;
  voice) build_images docker compose --profile voice build stt tts ;;
  *)
    echo "usage: $0 core|worker|voice" >&2
    exit 2
    ;;
esac
