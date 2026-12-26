#!/usr/bin/env bash
# Shared parts of scripts/attest.sh and scripts/deploy.sh (Phase 17 D5, ADR-025).
#
# The own images never go through a registry. What the owner signs is therefore a file: images.json
# with the commit and the digest of every image, one SBOM per image, and the report of all gates.
# Sourced after scripts/lib/images.sh, with $root set.
# shellcheck shell=bash

release_dir="${PF_RELEASE_DIR:-$root/release}"
# The public key of the owner, a committed file; the private one is never on this host (OD-10).
release_key="$root/infra/signing/cosign.pub"

release_fail() {
  echo "REFUSED: $*" >&2
  return 1
}

# release_cosign <mounted directory> <cosign arguments...>: no network, nothing but this directory.
release_cosign() {
  local directory="$1"
  shift
  docker run --rm --network none --read-only --tmpfs /tmp --cap-drop ALL \
    --user "$(id -u):$(id -g)" -e HOME=/tmp -e COSIGN_PASSWORD \
    -v "$directory:/release" -w /release "$(pf_image cosign)" "$@"
}

release_config() { # release_config <profile>
  PF_VPN_BIND_IP="${PF_VPN_BIND_IP:-127.0.0.1}" \
    docker compose --env-file /dev/null --profile "$1" config --format json
}

# release_own_images <profile>: names of the images that this repository builds.
release_own_images() {
  release_config "$1" | jq -r '[.services[] | select(.build) | .image] | unique[]'
}

image_digest() {
  docker image inspect --format '{{.Id}}' "$1" 2>/dev/null
}

sha256_of() {
  openssl dgst -sha256 -r "$1" | cut -d' ' -f1
}

# Every image of the profile is an own one or pinned by the digest of infra/IMAGES.lock.
check_pins() { # check_pins <profile>
  local reference digest failed=0
  while IFS= read -r reference; do
    digest="${reference##*@}"
    if [[ "$reference" != *@sha256:* ]]; then
      release_fail "image is not pinned by digest: $reference" || failed=1
    elif ! awk -v want="${reference%@*}" -v digest="$digest" \
      '!/^#/ && $2 == want && $3 == digest { found = 1 } END { exit !found }' infra/IMAGES.lock; then
      release_fail "digest is not the one of infra/IMAGES.lock: $reference" || failed=1
    fi
  done < <(release_config "$1" | jq -r '[.services[] | select(.build | not) | .image] | unique[]')
  return "$failed"
}

# verify_signature <file in the release directory>: signed by the owner, and unchanged since.
verify_signature() {
  if [[ ! -f "$release_dir/$1" || ! -f "$release_dir/$1.bundle" ]]; then
    release_fail "missing file or signature: $1"
    return 1
  fi
  cp "$release_key" "$release_dir/.owner.pub"
  if ! release_cosign "$release_dir" verify-blob --key .owner.pub --bundle "$1.bundle" \
    --insecure-ignore-tlog=true "$1" >/dev/null 2>&1; then
    release_fail "the signature does not match: $1"
    return 1
  fi
}

# Critical and High findings of all SBOMs without a waiver, one per line, two spaces between the
# columns: image, severity, id, package, fix, and what can be done here:
#   update    a newer Debian, Python or Node package has the fix
#   embedded  the fix exists, but the flawed part is compiled into a package of somebody else
#             (Go in age, ffmpeg in the wheel of OpenCV): only its next release brings it
#   unfixed   there is no fix
# The vulnerability database is refreshed when that is possible; grype refuses one older than five days.
sbom_findings() { # sbom_findings <directory with the SBOMs>
  local directory="$1" waivers sbom
  waivers="$(pf_waivers grype | jq -Rn '[inputs]')" || return 1
  # The image has no /tmp that this user may write, and the download of the database needs one.
  mkdir -p "$root/.cache/grype" "$root/.cache/grype-tmp"
  for sbom in "$directory"/*.json; do
    docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e GRYPE_DB_CACHE_DIR=/db \
      -e GRYPE_CHECK_FOR_APP_UPDATE=false -v "$root/.cache/grype-tmp:/tmp" \
      -v "$root/.cache/grype:/db" -v "$sbom:/sbom.json:ro" \
      "$(pf_image grype)" sbom:/sbom.json --output json >"$root/.cache/grype/result.json" || return 1
    jq -r --arg image "$(basename "$sbom" .json)" --argjson waivers "$waivers" '
      .matches[]
      | select(.vulnerability.severity == "High" or .vulnerability.severity == "Critical")
      | ([.vulnerability.id] + [.relatedVulnerabilities[].id]) as $ids
      | select(any($ids[]; . as $id | $waivers | index($id)) | not)
      | [$image, .vulnerability.severity, .vulnerability.id, .artifact.name + "@" + .artifact.version,
         "fix: " + (.vulnerability.fix.versions | join(" ") | if . == "" then "none" else . end),
         (if .vulnerability.fix.state != "fixed" then "unfixed"
          elif .artifact.type | IN("deb", "python", "npm") then "update" else "embedded" end)]
      | join("  ")' "$root/.cache/grype/result.json" | sort -u
  done
}
