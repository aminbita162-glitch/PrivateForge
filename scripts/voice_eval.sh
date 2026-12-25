#!/usr/bin/env bash
# The real voice models (Phase 14 D5): word error rate and real time factor of the two services,
# with the user, memory, CPU and process limits of docker-compose.yml and without any network.
# The push pipeline uses scripted engines; this runs in nightly.yml and at the owner's.
# Usage: scripts/voice_eval.sh                 synthetic sentences, both services
#        scripts/voice_eval.sh --owner DIR     [M] own recordings with their words (bench_stt.py);
#            read-only, outside of the repository; numbers only are printed
#        scripts/voice_eval.sh --listen DIR    [M] writes Persian speech and a rating form to DIR
# PF_STT_MODEL selects the recognition model (small, large-v3-turbo). PF_VOICE_MAX_WER and
# PF_VOICE_MAX_RTF change the limits; the target of the phase is a real time factor of 0.5.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
model="${PF_STT_MODEL:-large-v3-turbo}"

for svc in stt tts; do
  if ! docker image inspect "pf-$svc:local" >/dev/null 2>&1; then
    echo "FAIL: voice_eval: pf-$svc:local not found (docker compose --profile voice build)" >&2
    exit 1
  fi
done
args=(--max-wer "${PF_VOICE_MAX_WER:-1.0}" --max-rtf "${PF_VOICE_MAX_RTF:-0.5}")
mounts=()
case "${1:-}" in
  "") ;;
  --owner | --listen)
    if [[ $# -ne 2 || ! -d "$2" ]]; then
      echo "usage: $0 [--owner DIR | --listen DIR]" >&2
      exit 2
    fi
    own="$(cd "$2" && pwd -P)"
    if [[ "$own/" == "$root/"* ]]; then
      echo "FAIL: private recordings and speech must stay outside of the repository" >&2
      exit 1
    fi
    mode=ro
    if [[ "$1" == --listen ]]; then mode=rw; fi
    mounts+=(-v "$own:/own:$mode")
    args+=("$1" /own)
    ;;
  *)
    echo "usage: $0 [--owner DIR | --listen DIR]" >&2
    exit 2
    ;;
esac
scripts/fetch_models.sh --voice "$model"

started=()
cleanup() {
  if [[ ${#started[@]} -gt 0 ]]; then docker rm --force "${started[@]}" >/dev/null; fi
}
trap cleanup EXIT
# The images carry the compose project label; without it this is no part of the stack.
common=(--detach --read-only --tmpfs /tmp:size=64m --cap-drop ALL --pids-limit 128
  --security-opt no-new-privileges:true --label com.docker.compose.project= -e HOME=/tmp)
stt="$(docker run "${common[@]}" --network none --user 10004:10004 --memory 4g --cpus 4 \
  -e PF_STT_MODEL="$model" -v "$root/.cache/models/voice/stt:/models:ro" pf-stt:local)"
started+=("$stt")
# Piper varies its speech at random: the word error rate of one and the same build moved between
# 0.53 and 0.74. The benchmark therefore speaks without variation; people hear the normal voice.
variation=(-e PF_TTS_REPEATABLE=1)
if [[ "${1:-}" == --listen ]]; then variation=(-e PF_TTS_REPEATABLE=0); fi
# One loopback interface for all three containers and nothing else.
tts="$(docker run "${common[@]}" --network "container:$stt" --user 10005:10005 --memory 1g --cpus 2 \
  -e PF_TTS_VOICE_EN=en_US-ljspeech-medium -e PF_TTS_VOICE_FA=fa_IR-amir-medium \
  "${variation[@]}" \
  -v "$root/.cache/models/voice/tts:/models:ro" pf-tts:local)"
started+=("$tts")
for probe in "$stt:9000" "$tts:9001"; do
  for attempt in $(seq 1 60); do
    if docker exec "${probe%%:*}" python -c \
      "import urllib.request as u; u.urlopen('http://127.0.0.1:${probe##*:}/health', timeout=3)" 2>/dev/null; then
      break
    fi
    if [[ $attempt -eq 60 ]]; then
      docker logs "${probe%%:*}" >&2
      echo "FAIL: voice_eval: a service did not start" >&2
      exit 1
    fi
    sleep 1
  done
done
docker run --rm --network "container:$stt" --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$root/scripts/bench_stt.py:/bench_stt.py:ro" ${mounts[@]+"${mounts[@]}"} \
  "$(pf_image python)" python /bench_stt.py "${args[@]}"
for id in "$stt" "$tts"; do
  echo "peak memory: $(docker exec "$id" cat /sys/fs/cgroup/memory.peak 2>/dev/null || echo unknown) bytes"
done
