#!/usr/bin/env bash
# The real embedding model (Phase 13 D1, D10): it fits into the memory of the worker, and Recall@6
# on the golden set is at least 0.8 (C9). Runs in the worker image (scripts/up.sh builds it)
# without a network. The push pipeline uses a fake model; this runs in nightly.yml.
# Usage: scripts/rag_eval.sh               (synthetic set, model of infra/models.lock)
#        scripts/rag_eval.sh --owner DIR   ([M] own set outside of the repository, read-only:
#            notes.jsonl with {"id", "text"} and questions.jsonl with {"text", "note"})
# PF_EMBEDDING_MODEL selects another model of infra/models.lock. No text of a set is printed.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
model="${PF_EMBEDDING_MODEL:-bge-m3-int8}"

if ! docker image inspect pf-worker:local >/dev/null 2>&1; then
  echo "FAIL: rag_eval: image pf-worker:local not found (scripts/up.sh)" >&2
  exit 1
fi
args=()
mounts=()
if [[ "${1:-}" == --owner ]]; then
  if [[ $# -ne 2 || ! -f "$2/notes.jsonl" || ! -f "$2/questions.jsonl" ]]; then
    echo "usage: $0 [--owner DIR]" >&2
    exit 2
  fi
  own="$(cd "$2" && pwd -P)"
  if [[ "$own/" == "$root/"* ]]; then
    echo "FAIL: private texts must stay outside of the repository" >&2
    exit 1
  fi
  mounts+=(-v "$own:/own:ro")
  args+=(--owner /own)
fi
scripts/fetch_models.sh --embedding "$model"
# The image carries the compose project label; without it this is no part of the stack.
common=(--rm --network none --label com.docker.compose.project= -e HOME=/tmp -e LC_ALL=C.UTF-8
  -e TZ=UTC -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/work/backend:/work/tests/corpora
  -v "$root:/work:ro" -w /work --entrypoint python)
# The same user, memory, CPU and process limits as the service in docker-compose.yml.
docker run "${common[@]}" --user 10002:10002 --memory 1g --memory-swap 1g --cpus 1 --pids-limit 128 \
  --read-only --tmpfs /tmp:size=1g pf-worker:local \
  tests/corpora/rag_limits.py .cache/models/embedding "$model"
docker run "${common[@]}" ${mounts[@]+"${mounts[@]}"} --user "$(id -u):$(id -g)" pf-worker:local \
  tests/corpora/rag_eval.py --model "$model" --files ".cache/models/embedding/$model" \
  ${args[@]+"${args[@]}"}
