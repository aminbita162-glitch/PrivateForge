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
| alembic | 1.20.1 | migrations 0001-0006 (Phase 4 D1) | MIT | 4 |
| asyncpg | 0.32.0 | async PostgreSQL driver, TLS (B5, Phase 4 D2) | Apache-2.0 | 4 |
| sqlalchemy | 2.1.10 | async engine/session, models (B5, Phase 4 D2) | MIT | 4 |
| greenlet | 3.5.6 | async bridge required by sqlalchemy async (companion, KG-016) | MIT AND PSF-2.0 | 4 |
| openai | 3.63.0 | official SDK of the configured API provider (B5, C12) | Apache-2.0 | 7 |
| httpx2 | 2.18.0 | HTTP client the SDK requires; carries proxy, TLS and timeouts (companion, KG-026) | BSD-3-Clause | 7 |
| pyotp | 2.12.4 | TOTP, RFC 6238 (B5, C4; 2.12.5 is younger than 14 days) | MIT | 6 |
| structlog | 26.1.0 | structured logging (B5) | MIT OR Apache-2.0 | 2 |
| argon2-cffi | 25.1.0 | Argon2id KEK derivation (B5, C3, Phase 5) | MIT | 5 |
| cryptography | 51.0.1 | AES-256-GCM, HKDF, AESGCM primitives (PyCA, B5, C3, Phase 5) | Apache-2.0 OR BSD-3-Clause | 5 |
| uuid-utils | 1.3.0 | UUIDv7 (B5) | BSD-3-Clause | 2 |
| uvicorn | 0.55.0 | ASGI server, one process (B5, B7) | BSD-3-Clause | 2 |
| zxcvbn | 4.5.0 | password strength estimate, offline (B5, C4) | MIT | 6 |
| openpyxl | 3.1.5 | XLSX parsing in the worker (Phase 12 D2; brings et-xmlfile 2.0.0, MIT) | MIT | 12 |
| pillow | 13.0.0 | image decoding, clean re-encoding, black boxes (C8) | MIT-CMU (KG-042) | 12 |
| pypdfium2 | 5.15.2 | PDF text and rendering in the worker, build without JavaScript (Phase 12 D2) | BSD-3-Clause AND Apache-2.0 | 12 |
| python-docx | 1.2.0 | DOCX parsing in the worker (brings lxml 6.2.1, BSD-3-Clause) | MIT | 12 |
| python-magic | 0.4.27 | file type by content, binding of libmagic (C8) | MIT | 12 |
| python-multipart | 0.0.34 | multipart form parsing for FastAPI (companion, KG-042) | Apache-2.0 | 12 |
| rapidocr-onnxruntime | 1.4.4 | OCR engine 2 with its models in the wheel (ADR-014; brings onnxruntime MIT, opencv-python Apache-2.0, shapely BSD-3-Clause, pyclipper MIT, protobuf BSD-3-Clause, flatbuffers Apache-2.0, six MIT) | Apache-2.0 | 12 |
| sentencepiece | 0.2.3 | tokenizer of the embedding model in the worker (ADR-030); no dependencies | Apache-2.0 | 13 |
| tree-sitter | 0.27.0 | syntax trees for code chunks (C8) | MIT | 12 |
| tree-sitter-bash / -javascript / -json / -python / -typescript | 0.25.1 / 0.25.0 / 0.24.8 / 0.25.0 / 0.23.2 | grammars as separate wheels; the collected language pack is not used because it downloads native code at run time | MIT | 12 |
| presidio-analyzer | 2.2.366 | recognizer framework of the redactor (B5, Phase 9 D1) | MIT | 9 |
| spacy | 3.8.18 | English named entities (B5, Phase 9 D1; 3.8.21 is younger than 14 days) | MIT | 9 |
| regex | 2026.12.2 | rule patterns with a per-match timeout (Phase 9 D2) | Apache-2.0 AND CNRI-Python (KG-033) | 9 |
| pyyaml | 6.0.4 | rules files (Phase 9 D2; 6.0.5 is younger than 14 days) | MIT | 9 |

Phase 5 transitives of the crypto stack (pulled by argon2-cffi/cryptography,
licenses from PyPI metadata): argon2-cffi-bindings 26.2.0 (MIT), cffi 2.1.1
(MIT-0), pycparser 3.12 (BSD-3-Clause, only outside PyPy).

Phase 7 transitives of the SDK: httpcore2 2.18.0 (BSD-3-Clause), jiter 0.19.0 (MIT),
sniffio 1.3.1 (MIT OR Apache-2.0), truststore 0.10.5 (MIT); httpx2-jsfetch is locked for
emscripten only and never installed.

Notable transitive: opentelemetry-api 1.46.1 (Apache-2.0) is a hard requirement of
fastapi. It is the no-op API only (no SDK, no exporter installed; a test asserts
this) and FastAPI telemetry is disabled explicitly in `app/main.py`.
Phase 4 transitives of the database stack: Mako 1.4.3 (MIT, alembic
templates), typing-extensions 4.16.0 (PSF-2.0, already present). greenlet
3.5.6 is pinned directly (KG-016): the lock gate requires exact pins, so the
sqlalchemy `[asyncio]` extra is expressed as an explicit companion pin.

## Voice services (infra/voice/requirements-{stt,tts}.in, Phase 14)

Each service has an image and a lock file of its own; nothing of them is in the backend image.

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| faster-whisper | 1.2.1 | speech to text (brings ctranslate2 MIT, onnxruntime MIT, tokenizers Apache-2.0, huggingface_hub Apache-2.0, offline) | MIT | 14 |
| av | 19.0.2 | decodes the recordings (WebM, MP4); the wheel holds FFmpeg libraries (LGPL/GPL, in the pf-stt container only) | BSD-3-Clause | 14 |
| numpy | 2.5.5 | samples for the recognizer | BSD-3-Clause | 14 |
| piper-tts | 1.9.0 | text to speech with espeak-ng; a separate service in the pf-tts container, never imported by the application (R-071) | GPL-3.0-or-later | 14 |

## Backend development (backend/requirements-dev.in)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| pytest | 9.2.0 | tests (B5) | MIT | 2 |
| pytest-asyncio | 1.5.0 | async tests (B5) | Apache-2.0 | 4 |
| pytest-randomly | 5.1.0 | random test order, printed seed (B5) | MIT | 2 |
| pytest-cov | 7.1.0 | coverage (B5) | MIT | 2 |
| hypothesis | 6.170.28 | property tests (B5) | MPL-2.0 | 2 |
| httpx | 0.29.0 | HTTP client, ASGI test transport (B5) | BSD-3-Clause | 2 |
| ruff | 0.17.6 | lint + format (B5) | MIT | 2 |
| mypy | 2.4.1 | strict type check (B5) | MIT | 2 |
| types-zxcvbn | 4.5.0.20261204 | type stubs of zxcvbn (companion, KG-021) | Apache-2.0 | 6 |
| types-pyyaml | 6.0.12.20261122 | type stubs for mypy --strict (companion, KG-033) | Apache-2.0 | 9 |
| types-regex | 2026.11.30.20261201 | type stubs for mypy --strict (companion, KG-033) | Apache-2.0 | 9 |
| mutmut | 3.10.0 | mutation testing of the privacy package (ADD-19) | BSD-3-Clause | 9 |

## Backend toolchain (backend/requirements-tools.in)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| uv | 0.13.13 | lock + hashed install (B5 tooling) | MIT OR Apache-2.0 | 2 |
| pip-audit | 2.10.1 | Python advisory scan (Phase 2 D3) | Apache-2.0 | 2 |
| bandit | 1.9.4 | static analysis of the Python code (Phase 17 D1; brings stevedore Apache-2.0) | Apache-2.0 | 17 |

## Frontend runtime (frontend/package.json dependencies)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| react | 18.3.1 | UI (B5, React 18) | MIT | 2 |
| react-dom | 18.3.1 | UI rendering (B5) | MIT | 2 |
| @tanstack/react-query | 5.108.4 | server state (B5, Phase 8 D1); 5.108.5+ is younger than the lock cutoff | MIT | 8 |
| zustand | 5.1.0 | client state (B5, Phase 8 D1) | MIT | 8 |
| react-markdown | 10.1.0 | markdown rendering (B5, Phase 8 D4) | MIT | 8 |
| remark-gfm | 4.0.1 | tables in markdown (companion of react-markdown, KG-030) | MIT | 8 |
| rehype-sanitize | 6.0.0 | hardened sanitization schema (B5, Phase 8 D4) | MIT | 8 |
| dompurify | 3.5.1 | Trusted Types default policy allow-list (B5, Phase 8 D2) | (MPL-2.0 OR Apache-2.0) | 8 |
| highlight.js | 11.12.0 | class-based code highlighting (B5, Phase 8 D4) | BSD-3-Clause | 8 |
| react-i18next | 18.0.3 | fa/en catalogs (B5, Phase 8 D5) | MIT | 8 |
| i18next | 27.2.11 | i18n core (companion of react-i18next, KG-030) | MIT | 8 |
| vazirmatn | 33.0.3 | self-hosted Persian/Latin font (B5, Phase 8 D4); OFL font asset, not linked code (KG-030) | SIL OFL 1.1 | 8 |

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
| @vitest/coverage-v8 | 5.1.2 | coverage of the frontend logic (A5, Phase 8) | MIT | 8 |
| lowlight | 3.3.0 | highlight.js through hast for class-based code blocks without innerHTML (companion of the named highlight.js, KG-030) | MIT | 8 |
| hast-util-to-jsx-runtime | 2.3.7 | hast-to-React conversion for the same (companion of lowlight, KG-030) | MIT | 8 |
| @playwright/test | 1.65.2 | e2e tests (B5, Phase 8 D7/D8) | Apache-2.0 | 8 |
| @axe-core/playwright | 4.14.1 | accessibility checks in e2e (B5, ADD-28) | MPL-2.0 | 8 |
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
| aquasec/trivy (container) | 0.77.0 | vulnerability scan of lock files and, since Phase 17, of the images | Apache-2.0 | 2 |
| semgrep/semgrep (container) | 1.189.0 | static analysis with own rules, no network (Phase 17 D1); separate tool, not linked | LGPL-2.1 | 17 |
| zaproxy/zap-stable (container) | 2.17.1 | baseline scan of the browser stack (Phase 17 D1) | Apache-2.0 | 17 |
| anchore/syft (container) | 1.57.2 | SBOM of every own image (Phase 17 D5) | Apache-2.0 | 17 |
| anchore/grype (container) | 0.122.1 | vulnerabilities of the SBOMs (Phase 17 D1) | Apache-2.0 | 17 |
| cosign (container) | 3.1.6 | signatures with the offline key of the owner, no transparency log (Phase 17 D5) | Apache-2.0 | 17 |
| grafana/k6 (container) | 2.4.0 | load and soak test (Phase 17 D3); separate tool, not linked | AGPL-3.0 | 17 |

Container digests: `infra/IMAGES.lock`. Local tools installed with Homebrew
(shellcheck, age, sops) are listed in `docs/BASELINE.md`.

## Container images and services (infra/IMAGES.lock, Phase 3)

Pinned by multi-arch index digest (R-072); release at least 14 days old (R-070).
Licences from the upstream repository licence metadata or the Debian copyright file.

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| caddy (official image) | 2.11.9-alpine (release 2026-11-05) | reverse proxy, TLS, static SPA (B5, C1.4) | Apache-2.0 | 3 |
| playwright (official image) | v1.65.2-noble (release 2026-12-01) | e2e browsers matching the pinned @playwright/test (Phase 8 D7/D8) | Apache-2.0 | 8 |
| ollama (official image) | 0.40.22 (release 2026-12-05) | base of the local model server image, FULL profile (Phase 11 D1) | MIT | 11 |
| pgvector/pgvector | 0.8.7-pg16-trixie (PostgreSQL 16.16; 1.0.0 is younger than 14 days) | database (B5, C2) | PostgreSQL License (permissive) | 3 |
| debian | trixie-20261218-slim | base of the egress-gateway and unbound images | DFSG (per package) | 3 |
| prom/prometheus | v3.17.0 (release 2026-12-11) | numbers over time, FULL profile (Phase 15 D2) | Apache-2.0 | 15 |
| grafana/loki | 3.7.11 (built 2026-11-27) | logs over time, FULL profile (Phase 15 D2) | AGPL-3.0 (separate container service, R-071, KG-049) | 15 |
| grafana/grafana | 13.4.1 (security release, R-070) | dashboard, FULL profile (Phase 15 D2) | AGPL-3.0 (separate container service, R-071, KG-049) | 15 |
| restic/restic | 0.20.0 (release 2026-11-19) | encrypted backup repository, one-off containers without a network (B5, Phase 16 D1) | BSD-2-Clause | 16 |
| python | 3.12.16-slim-trixie (Phase 2 pin) | base of the backend, worker and voice images | PSF-2.0 | 3 |

## Debian packages in own images (Phase 3, KG-007)

| Name | Version | Image | Purpose | License | Phase added |
| --- | --- | --- | --- | --- | --- |
| squid | 6.13-2+deb13u4 | egress-gateway | CONNECT-only proxy with basic auth (C1.1) | GPL-2.0 (separate container service, R-071) | 3 |
| unbound | 1.26.3-0+deb13u1 | unbound | resolver, DNS over TLS (C1.2) | BSD-3-Clause | 3 |
| ca-certificates | trixie | unbound | trust store for DoT upstream verification | MPL-2.0 / GPL-2.0+ (data) | 3 |
| libmagic1t64 | trixie | backend, worker | file type by content (Phase 12 D1) | BSD-2-Clause | 12 |
| age | trixie (1.2.1) | backend | encrypts and decrypts exports, run as a separate process (Phase 16 D4) | BSD-3-Clause | 16 |
| tesseract-ocr | trixie (5.x) | worker | OCR engine 1, run as a separate process (Phase 12 D4) | Apache-2.0 | 12 |
| libgl1, libglib2.0-0t64 | trixie | worker | system libraries that the opencv-python wheel needs | MIT / LGPL-2.1+ (dynamic system libraries) | 12 |

## CI actions (Phase 3)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| actions/upload-artifact | v7.0.2 (`cf430e030ddbb5b0abf93d22962f4752f3646cd9`) | upload secret-free squid/unbound logs (Phase 3 D6) | MIT | 3 |
| actions/cache | v6.1.0 (`55cc8345863c7cc4c66a329aec7e433d2d1c52a9`) | language model cache, keyed by the hash of `infra/models.lock` (Phase 9) | MIT | 9 |

## Vendored data (infra/models.lock, Phase 6)

| Name | Version | Purpose | License | Phase added |
| --- | --- | --- | --- | --- |
| SecLists `Pwdb_top-1000000.txt` | commit `0aa4d39c6516e68840ed1c0a10a763d2710a7c1d` | common-password check (C4); `scripts/fetch_data.sh` keeps the entries of 14 or more characters in `backend/app/services/auth/common_passwords.txt` | MIT | 6 |
| en_core_web_md | 3.8.0 | English model in the images, `/opt/models` (ADR-028); not vendored in the repository | MIT | 9 |
| en_core_web_lg | 3.8.0 | benchmark candidate only (ADR-028); in no image | MIT | 9 |
| tessdata_fast eng, fas | 4.1.0 | language data of OCR engine 1, `/opt/tessdata` in the worker image | Apache-2.0 | 12 |
| bge-m3 int8 (ONNX) | Xenova/bge-m3 commit `4de13258303883538bd53b696b452bf8099f0858` | embedding model and tokenizer of BAAI/bge-m3 (ADR-030); mounted into the worker, in no image | MIT | 13 |
| multilingual-e5-large int8 (ONNX) | Xenova/multilingual-e5-large commit `00fc3aeb3dbb95842de2ac1961d33c6319acf57b` | alternative embedding model and tokenizer of intfloat/multilingual-e5-large (ADR-030); in no image | MIT | 13 |
| faster-whisper-small, faster-whisper-large-v3-turbo | commits `536b0662742c02347bc0e980a01041f333bce120`, `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf` | recognition models, one of them is used (ADR-031); mounted into stt, in no image | MIT | 14 |
| Piper voices en_US-ljspeech-medium, fa_IR-amir-medium | commit `6f75de497640247e030d7607ac2a5fe335b6f8e9` | voices (ADR-031); mounted into tts, in no image | MIT; recordings public domain and CC0 | 14 |
| DejaVu Sans Mono | 2.37 | renders the synthetic OCR corpus (`scripts/fetch_fonts.sh`); in no image | Bitstream Vera (permissive) | 12 |
| Vazirmatn Regular | 33.003 | renders the Persian part of the OCR corpus; in no image | SIL OFL 1.1 (KG-042) | 12 |
