# Dependencies (R-071)

Allowed licenses for libraries: MIT, BSD, Apache-2.0, ISC, MPL-2.0, PSF, Unlicense.
GPL software only as separate tools/containers, never linked into app code.
Version rule (R-070): newest stable release published before the lock cutoff
2026-12-05T00:00:00Z (>= 14 days old at resolution); exact pins; Python with hashes
(`scripts/lock.sh`), Node via `frontend/package-lock.json` (`npm install --before`).
Licenses are taken from the package metadata (PyPI `license_expression` /
classifiers, npm `license`).

## Backend runtime (backend/requirements.in)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| fastapi | 0.165.1 | HTTP framework (B5) | MIT | 2 |
| pydantic | 2.14.4 | validation (B5) | MIT | 2 |
| pydantic-settings | 2.16.4 | PF_ settings (Phase 2 D1) | MIT | 2 |
| structlog | 26.1.0 | structured logging (B5) | MIT OR Apache-2.0 | 2 |
| uuid-utils | 1.3.0 | UUIDv7 (B5) | BSD-3-Clause | 2 |
| uvicorn | 0.55.0 | ASGI server, one process (B5, B7) | BSD-3-Clause | 2 |

Notable transitive: opentelemetry-api 1.46.1 (Apache-2.0) is a hard requirement of
fastapi. It is the no-op API only (no SDK, no exporter installed; a test asserts
this) and FastAPI telemetry is disabled explicitly in `app/main.py`.

## Backend development (backend/requirements-dev.in)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| pytest | 9.2.0 | tests (B5) | MIT | 2 |
| pytest-randomly | 5.1.0 | random test order, printed seed (B5) | MIT | 2 |
| pytest-cov | 7.1.0 | coverage (B5) | MIT | 2 |
| hypothesis | 6.170.28 | property tests (B5) | MPL-2.0 | 2 |
| httpx | 0.29.0 | HTTP client, ASGI test transport (B5) | BSD-3-Clause | 2 |
| ruff | 0.17.6 | lint + format (B5) | MIT | 2 |
| mypy | 2.4.1 | strict type check (B5) | MIT | 2 |

## Backend toolchain (backend/requirements-tools.in)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| uv | 0.13.13 | lock + hashed install (B5 tooling) | MIT OR Apache-2.0 | 2 |
| pip-audit | 2.10.1 | Python advisory scan (Phase 2 D3) | Apache-2.0 | 2 |

## Frontend runtime (frontend/package.json dependencies)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| react | 18.3.1 | UI (B5, React 18) | MIT | 2 |
| react-dom | 18.3.1 | UI rendering (B5) | MIT | 2 |

## Frontend development (frontend/package.json devDependencies)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| vite | 8.4.1 | build (B5) | MIT | 2 |
| typescript | 6.0.3 | strict types (B5); newest version supported by typescript-eslint (< 6.1) | Apache-2.0 | 2 |
| tailwindcss | 4.3.5 | build-time CSS (B5) | MIT | 2 |
| @tailwindcss/vite | 4.3.5 | Tailwind's official Vite integration (companion, KG-003) | MIT | 2 |
| eslint | 10.16.0 | lint (B5) | MIT | 2 |
| @eslint/js | 10.0.1 | eslint recommended rules (companion, KG-003) | MIT | 2 |
| typescript-eslint | 8.74.0 | TypeScript parser/rules for eslint (companion, KG-003) | MIT | 2 |
| vitest | 5.1.2 | unit tests (B5) | MIT | 2 |
| @types/react | 18.3.32 | React 18 type definitions (companion, KG-003) | MIT | 2 |
| @types/react-dom | 18.3.7 | React DOM 18 type definitions (companion, KG-003) | MIT | 2 |
| @types/node | 26.6.11 | Node types for tests/config only (companion, KG-003) | MIT | 2 |

## CI and development tooling

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| actions/checkout | v7.0.1 (`3d3c42e5aac5ba805825da76410c181273ba90b1`) | CI checkout | MIT | 1 |
| rhysd/actionlint (container) | 1.7.12 | workflow lint (GX4) | MIT | 1 |
| gitleaks (container) | v8.30.1 | secret scan (GX5) | MIT | 1 |
| koalaman/shellcheck (container) | v0.12.0 | shell lint (GX6); separate tool, not linked | GPL-3.0 | 1 |
| python (container) | 3.12.16-slim-trixie | backend toolchain | PSF (CPython) | 2 |
| node (container) | 26.15.0-trixie-slim | frontend toolchain | MIT (Node.js) | 2 |
| aquasec/trivy (container) | 0.77.0 | filesystem vulnerability scan | Apache-2.0 | 2 |

Container digests: `infra/IMAGES.lock`. Local tools installed with Homebrew
(shellcheck, age, sops) are listed in `docs/BASELINE.md`.
