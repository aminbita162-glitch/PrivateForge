# Thin wrappers over scripts/ (see README.md).
.PHONY: ci lint test hygiene

ci:
	scripts/ci_local.sh

lint:
	scripts/run_shellcheck.sh
	scripts/run_actionlint.sh

test:
	tests/hygiene/test_checks.sh

hygiene:
	scripts/check_traces.sh
	scripts/check_case_collisions.sh
	scripts/check_modes.sh
	scripts/check_line_endings.sh
	scripts/check_workflow_parity.sh
	scripts/run_gitleaks.sh --history
