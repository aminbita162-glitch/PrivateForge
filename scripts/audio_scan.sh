#!/usr/bin/env bash
# No sound is stored (Phase 14 D6, G37). Run after dictation and read-aloud were used, with the
# stack still up: searches the database (plain dump), every volume of the stack, the logs of all
# services and the writable places of the backend and the voice services for audio files.
# The scanner proves in each place first that it would find some (tests/net/audio_scan.py).
# Usage: scripts/audio_scan.sh   (scripts/e2e.sh scan calls it for the e2e stack)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"

scratch="$root/.cache/ci/audio-scan"
image="$(pf_image python)"
compose() {
  docker compose --profile full --profile voice "$@"
}

for svc in postgres backend stt tts; do
  if [[ -z "$(compose ps -q "$svc")" ]]; then
    echo "FAIL: audio scan: $svc is not running" >&2
    exit 1
  fi
done
rm -rf "$scratch"
mkdir -p "$scratch/logs" "$scratch/probe"
trap 'rm -rf "$scratch"' EXIT

# Large values are written as hex in a dump; the scanner knows that form.
compose exec -T postgres pg_dump --username postgres --dbname pf >"$scratch/dump.sql"
if [[ ! -s "$scratch/dump.sql" ]]; then
  echo "FAIL: audio scan: the dump is empty" >&2
  exit 1
fi
# Every container of the stack, whatever its profile.
while read -r id name; do
  docker logs "$id" >"$scratch/logs/$name.log" 2>&1
done < <(docker ps --all --filter label=com.docker.compose.project=pf --format '{{.ID}} {{.Names}}')

mounts=()
while read -r volume; do
  mounts+=(-v "$volume:/scan/volumes/$volume:ro")
done < <(docker volume ls --quiet --filter label=com.docker.compose.project=pf)
if [[ ${#mounts[@]} -eq 0 ]]; then
  echo "FAIL: audio scan: the stack has no volumes" >&2
  exit 1
fi
# Root, because the data directory of the database is closed to everybody else: another user
# would read nothing and pass.
scanner() {
  docker run --rm --network none --user 0:0 -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$root/tests/net/audio_scan.py:/audio_scan.py:ro" \
    -v "$scratch:/scan/stack:ro" --tmpfs /probe "${mounts[@]}" "$image" \
    python /audio_scan.py "$@"
}
scanner --self-test /probe
scanner /scan/stack /scan/volumes

# The roots are read-only, so a tmpfs is the only place where a service could leave a file.
for svc in backend stt tts; do
  compose exec -T "$svc" python - --self-test /tmp <tests/net/audio_scan.py
  compose exec -T "$svc" python - /tmp /dev/shm <tests/net/audio_scan.py
done
echo "audio scan: PASS (G37: database, volumes, logs and tmpfs hold no sound)"
