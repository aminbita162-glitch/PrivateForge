#!/usr/bin/env bash
# Completeness of the documentation (Phase 17 D10, G30, GX7), see scripts/check_docs.py.
# Usage: scripts/check_docs.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"

git ls-files '*.py' '*.ts' '*.tsx' | docker run --rm --interactive --network none --read-only \
  -e PYTHONDONTWRITEBYTECODE=1 -v "$root:/work:ro" -w /work "$(pf_image python)" \
  python scripts/check_docs.py
