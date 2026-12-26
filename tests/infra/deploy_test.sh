#!/usr/bin/env bash
# Negative tests of scripts/deploy.sh (Phase 17 D5, G43): a good release is accepted, and one change
# at a time makes it refuse. Works in a clone with a key that exists only for this run; the images
# are the ones of this host (scripts/attest.sh prepare has described them). Starts nothing.
# Usage: tests/infra/deploy_test.sh   (after scripts/attest.sh prepare)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
if [[ ! -f "$root/release/images.json" ]]; then
  echo "FAIL: deploy: no statement (scripts/attest.sh prepare)" >&2
  exit 1
fi
work="$(mktemp -d "${TMPDIR:-/tmp}/pf-deploy.XXXXXX")"
work="$(cd "$work" && pwd -P)"
trap 'rm -rf "$work"' EXIT
COSIGN_PASSWORD="$(openssl rand -hex 16)"
export COSIGN_PASSWORD
git clone --quiet --no-local "$root" "$work/repo"
cd "$work/repo"
git config user.name "synthetic owner"
git config user.email "owner@example.test"
git config core.hooksPath /dev/null
mkdir -p .cache "$work/key"
if [[ -d "$root/.cache/grype" ]]; then cp -R "$root/.cache/grype" .cache/grype; fi

expect_refusal() { # expect_refusal <what> <text of the reason>
  local output
  if output="$(scripts/deploy.sh --verify-only 2>&1)"; then
    echo "FAIL: deploy accepted: $1" >&2
    exit 1
  fi
  if ! grep -qF "REFUSED: $2" <<<"$output"; then
    printf 'FAIL: deploy refused "%s" for another reason:\n%s\n' "$1" "$output" >&2
    exit 1
  fi
  echo "PASS: deploy refuses: $1"
}
restore() {
  rm -rf release
  cp -R "$work/good" release
}
edit() { # edit <file> <jq filter>
  jq "$2" "$1" >"$work/edited"
  cp "$work/edited" "$1"
}
sign() {
  scripts/attest.sh sign "$work/key" >/dev/null
}

expect_refusal "no public key" "no committed public key"
scripts/attest.sh keygen "$work/key" >/dev/null
expect_refusal "a public key that nobody committed" "no committed public key"
git add infra/signing/cosign.pub
# The findings of today are not the subject here: each gets a waiver that ends tomorrow.
cp -R "$root/release" release
tomorrow="$(date -u -v+1d +%Y-%m-%d 2>/dev/null || date -u -d tomorrow +%Y-%m-%d)"
scripts/attest.sh report | awk -F'  ' '{ print $3 }' | sort -u |
  awk -v day="$tomorrow" '{ print "| T-" NR " | " $1 " | any@0 | grype | synthetic | " day " | nobody |" }' \
    >>docs/WAIVERS.md
git add docs/WAIVERS.md
git commit --quiet -m "test: synthetic owner"
commit="$(git rev-parse HEAD)"
waivers="$(openssl dgst -sha256 -r docs/WAIVERS.md | cut -d' ' -f1)"
edit release/images.json ".commit = \"$commit\" | .waivers_sha256 = \"$waivers\""
jq '{commit, images: [.images[] | {name, digest}],
  gates: [{id: "G00", class: "D", title: "synthetic", status: "PASS"},
          {id: "G00", class: "M", title: "synthetic", status: "PENDING"}]}' \
  release/images.json >release/check_all.json
expect_refusal "a release without signatures" "missing file or signature: images.json"
sign
cp -R release "$work/good"
output="$(scripts/deploy.sh --verify-only)" || {
  echo "FAIL: deploy refuses a good release" >&2
  exit 1
}
grep -qF "VERIFIED: commit $commit" <<<"$output"
grep -qF "PENDING (owner): G00 [M]" <<<"$output"
echo "PASS: deploy accepts a release that is signed and complete"

sbom="$(jq -r '.images[0].sbom' release/images.json)"
other="sha256:$(printf '0%.0s' {1..64})"

edit release/images.json ".images[0].digest = \"$other\""
expect_refusal "a digest that was changed after the signature" "the signature does not match: images.json"
restore
edit release/images.json ".images[0].digest = \"$other\""
edit release/check_all.json ".images[0].digest = \"$other\""
sign
expect_refusal "an image that is not the signed one" "the image"
restore
rm "release/$sbom.bundle"
expect_refusal "an SBOM without a signature" "missing file or signature: $sbom"
restore
edit "release/$sbom" 'del(.artifacts[0])'
expect_refusal "an SBOM that was changed" "the signature does not match: $sbom"
sign
expect_refusal "an SBOM that is not the one of the statement" "another SBOM was signed"
restore
edit release/images.json 'del(.images[0])'
sign
expect_refusal "a statement without one of the images" "the signed images are not the ones"
restore
edit release/check_all.json '.gates[0].status = "FAIL"'
sign
expect_refusal "a report with a failed gate" "an automated gate is not PASS"
restore
edit release/check_all.json '.commit = "0000000000000000000000000000000000000000"'
sign
expect_refusal "a report of another commit" "the report belongs to another commit"
restore
COSIGN_PASSWORD="$COSIGN_PASSWORD" scripts/attest.sh sign "$work/key" >/dev/null
mkdir "$work/thief"
cp infra/signing/cosign.pub "$work/owner.pub"
scripts/attest.sh keygen "$work/thief" >/dev/null
cp "$work/owner.pub" infra/signing/cosign.pub
scripts/attest.sh sign "$work/thief" >/dev/null
expect_refusal "signatures of somebody else" "the signature does not match: images.json"
restore

# An SBOM with a package that has a known critical flaw (log4j-core 2.14.1, CVE-2021-44228).
edit "release/$sbom" '.artifacts += [{id: "synthetic", name: "log4j-core", version: "2.14.1",
  type: "java-archive", foundBy: "synthetic", locations: [], licenses: [], language: "java",
  cpes: ["cpe:2.3:a:apache:log4j:2.14.1:*:*:*:*:*:*:*"],
  purl: "pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1"}]'
checksum="$(openssl dgst -sha256 -r "release/$sbom" | cut -d' ' -f1)"
edit release/images.json ".images[0].sbom_sha256 = \"$checksum\""
sign
expect_refusal "an SBOM with a critical finding" "Critical or High findings without a waiver"
restore
echo "# changed" >>docker-compose.yml
expect_refusal "a checkout with local changes" "the checkout has local changes"
git checkout --quiet -- docker-compose.yml
sed -i.bak 's/^\(postgres .*sha256:\)..../\10000/' infra/IMAGES.lock
rm infra/IMAGES.lock.bak
git commit --quiet -am "test: another pin"
expect_refusal "a commit that was not signed" "another commit was signed"
commit="$(git rev-parse HEAD)"
edit release/images.json ".commit = \"$commit\""
edit release/check_all.json ".commit = \"$commit\""
sign
expect_refusal "an image with another digest than the lock" "digest is not the one of infra/IMAGES.lock"
echo "PASS: deploy"
