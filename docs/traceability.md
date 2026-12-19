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
