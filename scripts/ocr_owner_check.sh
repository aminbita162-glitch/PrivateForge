#!/usr/bin/env bash
# V11 [M], run by the owner: what the image pipeline hides in real screenshots (Phase 12).
# The pictures are read in the worker image without a network and are never copied into the
# repository. The result is judged by eye: no secret may be visible in an output picture.
# Usage: scripts/ocr_owner_check.sh IN_DIR OUT_DIR   (both outside of the repository)
#   Delete OUT_DIR afterwards; record date, number of pictures and verdict in docs/verify.md.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"

if [[ $# -ne 2 || ! -d "$1" ]]; then
  echo "usage: $0 IN_DIR OUT_DIR" >&2
  exit 2
fi
mkdir -p "$2"
in="$(cd "$1" && pwd -P)"
out="$(cd "$2" && pwd -P)"
for dir in "$in" "$out"; do
  if [[ "$dir/" == "$root/"* ]]; then
    echo "FAIL: private pictures must stay outside of the repository" >&2
    exit 1
  fi
done
if [[ "$in" == "$out" || -n "$(ls -A "$out")" ]]; then
  echo "FAIL: OUT_DIR must be an empty directory of its own" >&2
  exit 1
fi
if ! docker image inspect pf-worker:local >/dev/null 2>&1; then
  echo "FAIL: image pf-worker:local not found (scripts/up.sh builds it)" >&2
  exit 1
fi
# The image carries the compose project label; without it this is no part of the stack.
docker run --rm --network none --label com.docker.compose.project= --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e LC_ALL=C.UTF-8 -e OMP_THREAD_LIMIT=1 -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$root/backend/app:/work/app:ro" -v "$root/tests/corpora:/corpora:ro" \
  -v "$in:/in:ro" -v "$out:/out" -e PYTHONPATH=/work --entrypoint python pf-worker:local \
  /corpora/ocr_owner.py /in /out
echo "Now look at every picture in OUT_DIR, then delete the directory."
