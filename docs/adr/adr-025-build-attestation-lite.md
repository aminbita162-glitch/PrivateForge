# ADR-025: Build attestation lite

Status: Accepted. Extended in Phase 17 with the way it is done.

## Context

The owner needs to verify what was built and deployed. The images are built on the host and never go
through a registry, so there is no place to which signatures of images could be attached. The private
key must not be on the host and never in CI.

## Decision

Build attestation lite.

- `scripts/attest.sh prepare` writes `images.json` with the commit, the digest of every own image and the
  checksum of its SBOM (syft). `scripts/check_all.sh` writes the report of all gates for the same
  commit and digests.
- The owner signs these files as blobs with a cosign key pair (`attest.sh sign`), offline, without a
  transparency log: that log is a public service, and the names in it would leave the system. The digest
  inside of a signed file binds the image as strongly as a signature on the image.
- `scripts/deploy.sh` verifies everything with the public key of the repository and never builds. A pin
  that is not in `infra/IMAGES.lock`, a changed digest, a missing or foreign signature, a failed gate,
  another commit or a Critical or High finding without a waiver ends with `REFUSED`.
- Waivers are rows of `docs/WAIVERS.md`. The checksum of this file is in `images.json`, so a waiver is
  signed as well.
- Downloads and builds are separate stages. Only the stages `wheelhouse` and `packages` have a network;
  everything else runs with `--network=none` (`tests/infra/test_build_stages.py`).

## Consequences

Builds produce verifiable attestations; full SLSA provenance is out of scope. A statement holds for
the host on which the images were built, because builds are not reproducible bit by bit:
`scripts/repro_report.sh` lists the differences. CI has no key. `tests/infra/deploy_test.sh` makes one
for a single run and proves every refusal with it.
