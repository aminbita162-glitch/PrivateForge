#!/usr/bin/env bash
# Secret recall of the image pipeline on the synthetic OCR corpus (Phase 12 D4, D10, G20).
# Runs in the worker image (scripts/net.sh up builds it) without a network. The corpus is
# generated into .cache/ci/ocr and is never committed.
# Usage: scripts/ocr_eval.sh [arguments of tests/corpora/ocr_eval.py]
# PF_OCR_SEED selects other synthetic values (default 12).
#   CI takes a part of the corpus: scripts/ocr_eval.sh --every 5
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

if ! docker image inspect pf-worker:local >/dev/null 2>&1; then
  echo "FAIL: ocr_eval: image pf-worker:local not found (scripts/net.sh up)" >&2
  exit 1
fi
scripts/fetch_fonts.sh
rm -rf .cache/ci/ocr
mkdir -p .cache/ci/ocr
run() {
  # The image carries the compose project label; without it this is no part of the stack.
  docker run --rm --network none --label com.docker.compose.project= --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e LC_ALL=C.UTF-8 -e TZ=UTC -e OMP_THREAD_LIMIT=1 -e PYTHONDONTWRITEBYTECODE=1 \
    -e PYTHONPATH=/work/backend -v "$root:/work" -w /work --entrypoint python pf-worker:local "$@"
}
run tests/corpora/gen_ocr.py .cache/ci/ocr --seed "${PF_OCR_SEED:-12}"
# The same user, memory, CPU and process limits as the service in docker-compose.yml.
docker run --rm --network none --label com.docker.compose.project= --user 10002:10002 \
  --memory 1g --cpus 1 --pids-limit 128 --read-only --tmpfs /tmp:size=1g \
  -e HOME=/tmp -e LC_ALL=C.UTF-8 -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/code \
  -v "$root/backend/app:/code/app:ro" -v "$root/tests/corpora:/corpora:ro" \
  -v "$root/.cache/ci/ocr:/ocr:ro" --entrypoint python pf-worker:local \
  /corpora/ocr_limits.py /ocr
run tests/corpora/ocr_eval.py .cache/ci/ocr --report .cache/ci/ocr/report.json "$@"
