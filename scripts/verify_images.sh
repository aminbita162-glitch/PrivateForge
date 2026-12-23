#!/usr/bin/env bash
# V1 (docs/verify.md, owner definition): every base image is pinned by digest in
# infra/IMAGES.lock and the pin is verifiable with docker manifest inspect.
# For each pin: the pinned reference must resolve, and the manifest list must
# serve linux/amd64 and linux/arm64 (one pin works on both CI and DEV, R-072).
# Needs registry access (CI job deps-audit).
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
lock="$root/infra/IMAGES.lock"
if [[ ! -f "$lock" ]]; then
  echo "verify_images: $lock not found" >&2
  exit 1
fi

fails=0
count=0
while read -r name ref; do
  [[ -n "$name" ]] || continue
  count=$((count + 1))
  if ! json="$(docker manifest inspect "$ref" 2>/dev/null)"; then
    echo "FAIL: $name: docker manifest inspect failed: $ref" >&2
    fails=$((fails + 1))
    continue
  fi
  platforms="$(printf '%s' "$json" | jq -r 'if has("manifests") then [.manifests[].platform | select(.os == "linux") | .architecture] | unique | sort | join(",") else "not-a-manifest-list" end')"
  if [[ "$platforms" != "amd64,arm64" && "$platforms" != *amd64*arm64* ]]; then
    echo "FAIL: $name: pinned index does not serve linux/amd64 + linux/arm64 (found: ${platforms:-none})" >&2
    fails=$((fails + 1))
    continue
  fi
  echo "PASS: $name: digest resolves, linux/$platforms"
  # Without the tag: given both, docker looks the tag up and fails once upstream has moved it,
  # although the pinned digest still resolves.
done < <(awk '!/^#/ && NF >= 3 { sub(/:[^:\/]*$/, "", $2); print $1 " " $2 "@" $3 }' "$lock")

if [[ $count -eq 0 ]]; then
  echo "verify_images: no pins found in $lock" >&2
  exit 1
fi
if [[ $fails -ne 0 ]]; then
  echo "verify_images: $fails of $count pins failed" >&2
  exit 1
fi
echo "verify_images: all $count pins verified (V1)"
