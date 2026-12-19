#!/usr/bin/env bash
# Runs the pinned shellcheck container (GX6) over all tracked shell scripts
# (*.sh and scripts/git-hooks/*) or over the files given as arguments.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
image="$(pf_image shellcheck)"

files=()
if [[ $# -gt 0 ]]; then
  files=("$@")
else
  while IFS= read -r -d '' f; do
    files+=("$f")
  done < <(git ls-files -z -- '*.sh' 'scripts/git-hooks/*')
fi
if [[ ${#files[@]} -eq 0 ]]; then
  echo "PASS: shellcheck (no shell scripts)"
  exit 0
fi

docker run --rm --network none -v "$root:/mnt:ro" -w /mnt "$image" \
  --external-sources --severity=style "${files[@]}"
echo "PASS: shellcheck (${#files[@]} files)"
