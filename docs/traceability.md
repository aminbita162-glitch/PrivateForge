# Traceability

Maps each requirement / gate to its implementation and its test or check.

| Requirement / Gate | Phase | Implementation | Test / check | Status |
| --- | --- | --- | --- | --- |
| GX1 trace scan | 1 | scripts/check_traces.sh | tests/hygiene/test_checks.sh; CI hygiene | |
| GX2 case collisions | 1 | scripts/check_case_collisions.sh | tests/hygiene/test_checks.sh; CI hygiene | |
| GX3 workflow parity | 1 | scripts/check_workflow_parity.sh | tests/hygiene/test_checks.sh; CI hygiene | |
| GX4 actionlint | 1 | scripts/run_actionlint.sh | CI hygiene | |
| GX5 gitleaks history | 1 | scripts/run_gitleaks.sh, .gitleaks.toml | CI hygiene | |
| GX6 shellcheck | 1 | scripts/run_shellcheck.sh | CI hygiene | |
| GX7 baseline doc | 1 | docs/BASELINE.md | file present | |
| R-044 LF / modes | 1 | scripts/check_line_endings.sh, scripts/check_modes.sh | tests/hygiene/test_checks.sh; CI hygiene | |
| R-072 image pins | 1 | infra/IMAGES.lock, scripts/lib/images.sh | tests/hygiene/test_checks.sh | |
| R-052d toolchain pins | 2 | scripts/check_toolchain_pins.sh, infra/IMAGES.lock | tests/hygiene/test_checks.sh; CI hygiene | |
| Health endpoint | 2 | backend/app/api/v1/health.py | backend/tests/test_health.py | |
| Error envelope, R-066 | 2 | backend/app/core/errors.py | backend/tests/test_errors.py (canary property test) | |
| Request id UUIDv7 | 2 | backend/app/core/request_id.py, middleware.py | backend/tests/test_request_id.py | |
| B7 unsafe settings refused | 2 | backend/app/core/config.py | backend/tests/test_config.py | |
| Log scrubber (P7) | 2 | backend/app/core/logging.py | backend/tests/test_logging.py | |
| ADD-21 injected clock | 2 | backend/app/core/clock.py | backend/tests/test_clock.py | |
| ADD-11 single process | 2 | backend/app/main.py build_server_config | backend/tests/test_server.py | |
| R-014 no telemetry | 2 | backend/app/main.py TELEMETRY_OFF | backend/tests/test_telemetry.py | |
| R-068 coverage (report) | 2 | scripts/check_coverage.py | CI backend-coverage | |
| R-056 lock integrity | 2 | scripts/lock.sh, verify_locks.sh, verify_npm_lock.sh | CI backend-locks, frontend-install | |
| R-052a wheels | 2 | scripts/verify_wheels.sh | CI backend-wheels | |
| Dist CSP (C10) | 2 | scripts/check_dist_csp.mjs, frontend/vite.config.ts | frontend/tests/dist-csp.test.ts; CI frontend-dist-csp | |
| R-064 frontend rules | 2 | frontend/eslint.config.js | CI frontend-lint | |
| Supply chain | 2 | scripts/backend.sh audit, frontend.sh audit, run_trivy.sh | CI deps-audit | |
