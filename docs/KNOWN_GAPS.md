# Known gaps

Each entry: ID, description, impact, closing phase or owner action.

| ID | Gap | Impact | Closure |
| --- | --- | --- | --- |
| KG-001 | Development machine host toolchain differs from the pins: node v24.15.0 (pin 26.15.0 in `.nvmrc`) and python3.12 3.12.13 (pin 3.12.16 in `.python-version`). `scripts/verify_tools.sh` reports PIN MISMATCH. | None for verification: since Phase 2 all Python/Node steps run in the pinned toolchain containers locally and in CI. Host versions matter only for editor tooling. | Owner may install the pinned versions on the host; no repository change needed. |
| KG-002 | `docs/verify.md` rows V8 and V12 have no definition in PART A-C or Phase 1; V1, V4, V6, V7, V10, V11, V13, V14 are described by the phases that close them. | Descriptions only. | Filled in by the phase that closes each item. |
| KG-003 | Companion packages not named literally in PART B5 but required by the named stack: @types/react, @types/react-dom, @types/node (TypeScript types), typescript-eslint and @eslint/js (eslint for TypeScript), @tailwindcss/vite (Tailwind 4 build integration). TypeScript is held at 6.0.3 because typescript-eslint 8.74.0 supports < 6.1. | Dependency list only; all MIT/Apache-2.0. | Owner may veto any of them; replacement would be recorded here. |
| KG-004 | pytest `filterwarnings = error` has one narrow ignore for an import-time DeprecationWarning inside opentelemetry-api (pulled in by fastapi). Starlette's TestClient is not used (it warns about httpx); tests use httpx.ASGITransport. | No project warning is hidden. | Remove the ignore when fastapi/opentelemetry-api no longer emit it. |
