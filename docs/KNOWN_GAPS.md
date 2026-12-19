# Known gaps

Each entry: ID, description, impact, closing phase or owner action.

| ID | Gap | Impact | Closure |
| --- | --- | --- | --- |
| KG-001 | Development machine toolchain differs from the pins: node v24.15.0 (pin 26.15.0 in `.nvmrc`) and python3.12 3.12.13 (pin 3.12.16 in `.python-version`). `scripts/verify_tools.sh` reports PIN MISMATCH. | None in Phase 1 (no Node/Python code; CI hygiene uses pinned containers only). | Phase 2 introduces the toolchains; the owner installs the pinned versions locally before Phase 2 verification. |
| KG-002 | `docs/verify.md` rows V8 and V12 have no definition in PART A-C or Phase 1; V1, V4, V6, V7, V10, V11, V13, V14 are described by the phases that close them. | Descriptions only. | Filled in by the phase that closes each item. |
