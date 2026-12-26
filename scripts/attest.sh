#!/usr/bin/env bash
# Build attestation (Phase 17 D5, ADR-025, G43). What scripts/deploy.sh wants to see.
# Usage: scripts/attest.sh keygen DIR | prepare [PROFILE] | sign DIR | report [--fixable]
#   keygen   key pair of the owner in DIR, which is outside of the repository and best on a stick.
#            Asks for a password. The public key goes to infra/signing/cosign.pub and is committed
#   prepare  release/: images.json with the commit and the digests of the built images of PROFILE
#            (default core), and one SBOM per image. Build first (scripts/up.sh or compose build)
#   sign     signs images.json, the SBOMs and check_all.json (scripts/check_all.sh) with the key in
#            DIR, on the machine of the owner, never in CI
#   report   Critical and High findings of the SBOMs that have no waiver; with --fixable (CI) one
#            that an update of a package removes is an error, and the others are only counted
# The password of the key comes from the terminal, or from COSIGN_PASSWORD in the tests.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/waivers.sh
source "$root/scripts/lib/waivers.sh"
# shellcheck source=scripts/lib/release.sh
source "$root/scripts/lib/release.sh"

usage() {
  sed -n '3,13p' "$0" >&2
  exit 2
}
key_directory() { # key_directory <DIR>: absolute, and outside of the repository
  local directory
  directory="$(cd "${1:?the directory of the key is missing}" && pwd -P)"
  if [[ "$directory/" == "$(pwd -P)/"* ]]; then
    echo "attest: the private key must not be inside of the repository" >&2
    exit 1
  fi
  printf '%s\n' "$directory"
}
ask_password() {
  if [[ -z "${COSIGN_PASSWORD+set}" ]]; then
    read -rsp "Password of the signing key: " COSIGN_PASSWORD </dev/tty
    echo >&2
  fi
  export COSIGN_PASSWORD
}

command="${1:-}"
[[ $# -gt 0 ]] && shift
case "$command" in
  keygen)
    directory="$(key_directory "${1:-}")"
    if [[ -e "$directory/cosign.key" ]]; then
      echo "attest: $directory/cosign.key exists; nothing was changed" >&2
      exit 1
    fi
    ask_password
    if [[ ${#COSIGN_PASSWORD} -lt 12 ]]; then
      echo "attest: use a password of 12 characters or more" >&2
      exit 1
    fi
    release_cosign "$directory" generate-key-pair >/dev/null 2>&1
    mkdir -p "$(dirname "$release_key")"
    cp "$directory/cosign.pub" "$release_key"
    echo "attest: private key in $directory/cosign.key (keep it offline, with a copy)"
    echo "attest: public key in ${release_key#"$root/"}: commit this file"
    ;;
  prepare)
    profile="${1:-core}"
    if [[ -n "$(git status --porcelain)" ]]; then
      echo "attest: commit or remove local changes first; the statement names a commit" >&2
      exit 1
    fi
    check_pins "$profile"
    rm -rf "$release_dir"
    mkdir -p "$release_dir/sbom"
    work="$(mktemp -d "${TMPDIR:-/tmp}/pf-attest.XXXXXX")"
    trap 'rm -rf "$work"' EXIT
    images='[]'
    while IFS= read -r image; do
      name="${image%%:*}"
      if ! digest="$(image_digest "$image")"; then
        echo "attest: image $image is missing; build it first" >&2
        exit 1
      fi
      docker save --output "$work/image.tar" "$image"
      # syft unpacks the image into /tmp: a disk, because the largest one is almost 2 GB.
      mkdir -p "$work/unpacked"
      docker run --rm --network none --read-only -v "$work/unpacked:/tmp" --cap-drop ALL \
        --user "$(id -u):$(id -g)" -e HOME=/tmp \
        -e SYFT_CHECK_FOR_APP_UPDATE=false -v "$work/image.tar:/image.tar:ro" "$(pf_image syft)" \
        scan docker-archive:/image.tar --quiet --source-name "$name" --source-version "$digest" \
        --output syft-json >"$release_dir/sbom/$name.json"
      rm -rf "$work/image.tar" "$work/unpacked"
      images="$(jq -c --arg name "$image" --arg digest "$digest" --arg sbom "sbom/$name.json" \
        --arg sha "$(sha256_of "$release_dir/sbom/$name.json")" \
        '. + [{name: $name, digest: $digest, sbom: $sbom, sbom_sha256: $sha}]' <<<"$images")"
      echo "attest: $image $digest, $(jq '.artifacts | length' "$release_dir/sbom/$name.json") packages"
    done < <(release_own_images "$profile")
    jq -n --arg commit "$(git rev-parse HEAD)" --arg profile "$profile" --argjson images "$images" \
      --arg waivers "$(sha256_of docs/WAIVERS.md)" \
      '{commit: $commit, profile: $profile, waivers_sha256: $waivers, images: $images}' \
      >"$release_dir/images.json"
    echo "attest: wrote $release_dir/images.json; next: scripts/check_all.sh, then attest.sh sign DIR"
    ;;
  sign)
    directory="$(key_directory "${1:-}")"
    for file in images.json check_all.json; do
      if [[ ! -f "$release_dir/$file" ]]; then
        echo "attest: $release_dir/$file is missing (attest.sh prepare, check_all.sh)" >&2
        exit 1
      fi
    done
    ask_password
    # The key is mounted read-only and never copied.
    while IFS= read -r file; do
      docker run --rm --network none --read-only --tmpfs /tmp --cap-drop ALL \
        --user "$(id -u):$(id -g)" -e HOME=/tmp -e COSIGN_PASSWORD -v "$release_dir:/release" \
        -v "$directory/cosign.key:/cosign.key:ro" -w /release "$(pf_image cosign)" sign-blob --yes \
        --key /cosign.key --bundle "$file.bundle" --tlog-upload=false --use-signing-config=false \
        "$file" >/dev/null 2>&1 || {
        echo "attest: signing $file failed (wrong password?)" >&2
        exit 1
      }
      echo "attest: signed $file"
    done < <(jq -r '"images.json", "check_all.json", .images[].sbom' "$release_dir/images.json")
    ;;
  report)
    findings="$(sbom_findings "$release_dir/sbom")"
    if [[ "${1:-}" != --fixable ]]; then
      if [[ -n "$findings" ]]; then printf '%s\n' "$findings"; fi
      exit 0
    fi
    # The others stop scripts/deploy.sh until the owner has decided; no commit can remove them.
    awk -F'  ' 'NF && $6 != "update" { n[$1 "  " $4 "  " $6]++ }
      END { for (key in n) print "grype: waits for a waiver: " key "  (" n[key] ")" }' <<<"$findings" | sort
    updates="$(awk -F'  ' '$6 == "update"' <<<"$findings")"
    if [[ -n "$updates" ]]; then
      printf '%s\n' "$updates"
      echo "FAIL: grype: an update removes these findings" >&2
      exit 1
    fi
    echo "PASS: grype (HIGH/CRITICAL with an update)"
    ;;
  *) usage ;;
esac
