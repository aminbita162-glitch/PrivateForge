#!/usr/bin/env bash
# Starts a release only when everything about it is proven (Phase 17 D5, ADR-025, G43):
#   1. the checkout is clean and is the commit that was signed
#   2. every foreign image is pinned by the digest of infra/IMAGES.lock
#   3. images.json, every SBOM and check_all.json have a valid signature of the owner
#   4. the images on this host have the signed digests, the SBOMs the signed checksums
#   5. the report belongs to the same commit and images, and every automated gate is PASS
#   6. no SBOM has a Critical or High finding without a waiver in the signed docs/WAIVERS.md
# It never builds. Any doubt ends with "REFUSED" and leaves the running containers alone.
# Usage: scripts/deploy.sh [--verify-only]
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/waivers.sh
source "$root/scripts/lib/waivers.sh"
# shellcheck source=scripts/lib/release.sh
source "$root/scripts/lib/release.sh"

verify_only=0
case "${1:-}" in
  "") ;;
  --verify-only) verify_only=1 ;;
  *)
    echo "usage: $0 [--verify-only]" >&2
    exit 2
    ;;
esac

manifest="$release_dir/images.json"
report="$release_dir/check_all.json"

if [[ ! -f "$release_key" ]] || ! git ls-files --error-unmatch "$release_key" >/dev/null 2>&1; then
  release_fail "no committed public key in infra/signing/cosign.pub (scripts/attest.sh keygen)"
fi
# Only after this line may anything in the manifest be believed.
verify_signature images.json
verify_signature check_all.json

commit="$(git rev-parse HEAD)"
[[ -z "$(git status --porcelain)" ]] || release_fail "the checkout has local changes"
[[ "$(jq -r .commit "$manifest")" == "$commit" ]] || release_fail "another commit was signed"
[[ "$(jq -r .waivers_sha256 "$manifest")" == "$(sha256_of docs/WAIVERS.md)" ]] ||
  release_fail "docs/WAIVERS.md is not the signed one"
profile="$(jq -r .profile "$manifest")"
check_pins "$profile"

# The signed list must be complete, not only correct.
[[ "$(jq -r '.images[].name' "$manifest" | sort)" == "$(release_own_images "$profile" | sort)" ]] ||
  release_fail "the signed images are not the ones of the profile $profile"
while IFS=$'\t' read -r name digest sbom checksum; do
  [[ "$(image_digest "$name" || true)" == "$digest" ]] ||
    release_fail "the image $name on this host is not the signed one"
  verify_signature "$sbom"
  [[ "$(sha256_of "$release_dir/$sbom")" == "$checksum" ]] || release_fail "another SBOM was signed: $sbom"
done < <(jq -r '.images[] | [.name, .digest, .sbom, .sbom_sha256] | @tsv' "$manifest")

[[ "$(jq -r .commit "$report")" == "$commit" ]] || release_fail "the report belongs to another commit"
jq -e --slurpfile manifest "$manifest" '
  (.images | sort_by(.name)) == ($manifest[0].images | map({name, digest}) | sort_by(.name))' \
  "$report" >/dev/null || release_fail "the report belongs to other images"
jq -e '[.gates[] | select(.class == "D")] | length > 0 and all(.[]; .status == "PASS")' \
  "$report" >/dev/null || release_fail "an automated gate is not PASS"

findings="$(sbom_findings "$release_dir/sbom")" || release_fail "the SBOMs could not be checked"
if [[ -n "$findings" ]]; then
  printf '%s\n' "$findings" >&2
  release_fail "Critical or High findings without a waiver (docs/WAIVERS.md, RB-03 section 5)"
fi

echo "VERIFIED: commit $commit, profile $profile, $(jq '.images | length' "$manifest") images"
jq -r '.gates[] | select(.status == "PENDING") | "PENDING (owner): \(.id) [\(.class)] \(.title)"' "$report"
if [[ $verify_only -eq 1 ]]; then
  exit 0
fi
export PF_NO_BUILD=1
scripts/up.sh
