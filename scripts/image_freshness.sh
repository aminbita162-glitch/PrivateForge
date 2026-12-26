#!/usr/bin/env bash
# Freshness of the pinned images (Phase 17 D7): has the tag of a pin moved to another digest since?
# That usually means a rebuild with security updates of the base system. Information only: a new
# digest is a deliberate commit in infra/IMAGES.lock (R-072), never an automatic one.
# Usage: scripts/image_freshness.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

moved=0 unknown=0 count=0
while read -r name reference digest resolved; do
  count=$((count + 1))
  if ! current="$(docker buildx imagetools inspect "$reference" --format '{{.Manifest.Digest}}' </dev/null 2>/dev/null)"; then
    echo "UNKNOWN  $name $reference: the registry did not answer"
    unknown=$((unknown + 1))
  elif [[ "$current" == "$digest" ]]; then
    echo "CURRENT  $name $reference (pinned $resolved)"
  else
    echo "MOVED    $name $reference: now $current (pinned $resolved)"
    moved=$((moved + 1))
  fi
done < <(awk '!/^#/ && NF >= 4 { print $1, $2, $3, $4 }' infra/IMAGES.lock)
echo "image_freshness: $count pins, $moved moved, $unknown unknown"
[[ $count -gt 0 && $unknown -lt $count ]]
