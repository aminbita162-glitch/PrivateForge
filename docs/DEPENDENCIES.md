# Dependencies (R-071)

Allowed licenses for libraries: MIT, BSD, Apache-2.0, ISC, MPL-2.0, PSF, Unlicense.
GPL software only as separate tools/containers, never linked into app code.

## Application dependencies

None yet (Phase 2 adds the backend and frontend toolchains).

## CI and development tooling

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| actions/checkout | v7.0.1 (`3d3c42e5aac5ba805825da76410c181273ba90b1`) | CI checkout | MIT | 1 |
| rhysd/actionlint (container) | 1.7.12 | workflow lint (GX4) | MIT | 1 |
| gitleaks (container) | v8.30.1 | secret scan (GX5) | MIT | 1 |
| koalaman/shellcheck (container) | v0.12.0 | shell lint (GX6); separate tool, not linked | GPL-3.0 | 1 |

Container digests: `infra/IMAGES.lock`. Local tools installed with Homebrew
(shellcheck, age, sops) are listed in `docs/BASELINE.md`.
