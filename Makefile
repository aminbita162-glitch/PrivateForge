# Thin wrappers over scripts/ (see README.md).
.PHONY: ci lint test hygiene backend frontend audit lock up down net

ci:
	scripts/ci_local.sh

lint:
	scripts/run_shellcheck.sh
	scripts/run_actionlint.sh
	scripts/backend.sh lint
	scripts/frontend.sh lint

test:
	tests/hygiene/test_checks.sh
	scripts/backend.sh test
	scripts/frontend.sh test

hygiene:
	scripts/check_traces.sh
	scripts/check_toolchain_pins.sh
	scripts/check_case_collisions.sh
	scripts/check_modes.sh
	scripts/check_line_endings.sh
	scripts/check_workflow_parity.sh
	scripts/run_gitleaks.sh --history

backend:
	scripts/backend.sh install
	scripts/backend.sh lint
	scripts/backend.sh typecheck
	scripts/backend.sh test
	scripts/backend.sh coverage

frontend:
	scripts/verify_npm_lock.sh
	scripts/frontend.sh lint
	scripts/frontend.sh typecheck
	scripts/frontend.sh test
	scripts/frontend.sh build
	scripts/frontend.sh dist-csp

audit:
	scripts/backend.sh audit
	scripts/frontend.sh audit
	scripts/run_trivy.sh

lock:
	scripts/lock.sh

up:
	scripts/up.sh

down:
	docker compose --profile core down

net:
	tests/infra/test_scripts.sh
	scripts/net.sh lint
	scripts/net.sh up
	scripts/net.sh nft
	scripts/net.sh egress
	scripts/net.sh smoke
	scripts/check_hardening.sh
