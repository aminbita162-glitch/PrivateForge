# Traceability

## Gates of PART E

Every gate with its requirement, decision, implementation, test and evidence. The evidence of class D
is a step of the pipeline (`# parity:<id>` in `.github/workflows/ci.yml`), that of L and M a row of
`docs/verify.md`. `scripts/gates.txt` has the same list for `scripts/check_all.sh`, which writes the
result of a commit to `release/check_all.json` (in CI: artifact `check-all`). Paths are shortened.

| Gate | Title | Requirement | ADR | Implementation | Test | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| G01 | Data-boundary statement in README and banner | B2 | ADR-001 | README.md, frontend PrivacyBanner | e2e 10-privacy | [D] docs e2e-test |
| G02 | No third-party service (egress and CSP) | R-014, P4 | ADR-003, ADR-016 | docker-compose.yml, infra/egress, infra/caddy | egress_test.sh, check_dist_csp.mjs | [D] net-egress e2e-test frontend-dist-csp |
| G03 | Local encrypted storage (canary scan, A4) | C3, A4 | ADR-007 | app/core/crypto, app/db/encrypted.py | canary_scan.sh | [D] net-canary |
| G04 | Three-level policy, fail-closed | C7, P1 | ADR-002 | app/services/router, app/services/privacy/gateway.py | router/test_policy.py, privacy/test_gateway.py | [D] backend-test |
| G05 | LOCAL_ONLY never reaches the external provider (code and capture, A3) | C7, B8, A3 | ADR-001, ADR-002 | app/services/router/policy.py, providers/registry.py | router/test_policy.py, local_only_capture.sh | [D] backend-test local-only-capture; [L] L-06 |
| G06 | store=false on every call | C12, B2 | ADR-004 | providers/openai_adapter.py, core/config.py | providers/test_openai_adapter.py | [D] backend-test |
| G07 | Egress allowlist E1-E17 (A2) | C1.1-C1.3, A2 | ADR-003 | infra/egress, infra/unbound, infra/nft | egress_test.sh E1-E17 | [D] net-egress; [L] L-03 L-07 |
| G08 | Envelope encryption | C3 | ADR-007, ADR-027 | app/core/crypto | core/crypto, tests/crypto | [D] backend-test net-db net-canary; [L] L-04 |
| G09 | AES-GCM, AAD, tamper | C3 | ADR-007 | app/core/crypto/aead.py, stream.py | core/crypto/test_aead.py, test_stream.py | [D] backend-test |
| G10 | No secrets in git, images and logs (A6) | R-013, P7, A6 | ADR-025 | render_secrets.sh, core/logging.py, .gitleaks.toml | scan_logs_for_secrets.sh, 15-log-canary | [D] gitleaks semgrep supply-chain-trivy net-logs e2e-scan |
| G11 | Rotation and escrow | C3, C11 | ADR-013 | registry.py, rotate_kek.sh, backup/escrow.sh | restore_test.sh, test_keystore_sql.py | [D] restore-drill-test net-db; [M] M-04 |
| G12 | Argon2id, TOTP, lockout | C4 | - | app/services/auth | test_auth_passwords.py, auth/test_login.py | [D] backend-test net-db; [L] L-05 |
| G13 | Cookies, CSRF, Origin | C4 | - | app/api/cookies.py, deps.py | auth/test_sessions.py, test_guards.py | [D] backend-test e2e-test |
| G14 | CSP and XSS (browser and ZAP) | C10 | ADR-008, ADR-009 | infra/caddy/Caddyfile, frontend/src/app/tt.ts | e2e 04-xss, 05-security, ZAP baseline | [D] e2e-test e2e-zap |
| G15 | Rate limits, upload limits, bombs | C4, C8 | ADR-024 | core/ratelimit.py, bodylimit.py, services/files/validate.py | auth/test_guards.py, files/test_validate.py, tests/fuzz | [D] backend-test fuzz |
| G16 | Re-authentication | C4 | - | AuthService.reauth | auth/test_sessions.py | [D] backend-test |
| G17 | Redaction recall and precision (A8) | C7, A8 | ADR-005, ADR-028 | app/services/privacy | redact-eval, test_evaluation.py | [D] backend-redact-eval |
| G18 | Persian identifiers | C7 | ADR-005 | privacy/detectors, rules/*.yaml | test_persian.py, redact-eval | [D] backend-redact-eval |
| G19 | Exact preview equals payload | C7 | ADR-001 | ChatService.preview | test_privacy_path.py, e2e 10-privacy | [D] backend-test e2e-test |
| G20 | Image sanitizing, hash-bound approval, OCR (A9) | C8, A9 | ADR-012, ADR-014 | services/files/images.py, approvals.py, workers/ocr.py | test_images.py, ocr_eval.sh, e2e 11-files | [D] backend-test net-ocr e2e-test; [M] V11 |
| G21 | Egress audit without content | C7.1 | ADR-019 | app/db/egressaudit.py | test_gateway.py, test_privacy_sql.py | [D] backend-test net-db |
| G22 | Container hardening | C1.5 | ADR-003 | docker-compose.yml x-hardening | check_hardening.sh, test_compose_policy.py | [D] net-hardening net-compose-lint |
| G23 | Healthchecks and restart behavior | C1, S1 | ADR-010, ADR-026 | healthchecks, main.py, workers/queue.py | smoke_test.sh, chaos_test.sh | [D] net-up net-smoke chaos-suite |
| G24 | Backup and restore drill (A7) | C11, S4, A7 | ADR-013 | scripts/backup, restore_drill.sh | restore_test.sh | [D] restore-drill-test; [M] V14 |
| G25 | Log scrubbing | P7, R-063 | - | core/logging.py, log_canary.sh | test_logging.py, 15-log-canary | [D] backend-test e2e-scan |
| G26 | Alerts | C11 | - | services/observability, alerts.sh | test_alerts.py, alerts_test.sh | [D] backend-test net-db |
| G27 | Coverage and all tests green (A5) | R-068, A5 | - | check_coverage.py | all suites | [D] backend-coverage backend-test frontend-test selftest |
| G28 | Chaos CH-1 to CH-11 | Phase 17 D2 | ADR-010, ADR-026 | core/errors.py, chat/service.py, workers/queue.py | tests/chaos/chaos_test.sh | [D] chaos-suite |
| G29 | Load with the bounds of CI (A1) | S2, A1 | ADR-026 | services/chat/orchestrator.py | tests/load, overhead_bench.py | [D] net-load net-db; [M] M-02 M-05 M-06 |
| G30 | Documentation complete | Phase 17 D10 | - | docs/ | check_docs.py | [D] docs |
| G31 | Proxy authentication and reconciliation | C1.1, DEV-13 | ADR-003 | infra/egress/squid.conf, reconcile.sh | egress_test.sh E12 E15, reconcile_test.sh | [D] net-egress net-db |
| G32 | DDL integrity and drift | C2 | - | backend/alembic, app/db/drift.py | tests/db/test_migrations.py | [D] net-db backend-openapi |
| G33 | Crypto-shred of files and messages | C3, C8 | ADR-007, ADR-024 | files/purge.py, registry.forget_conversation | test_files_sql.py, test_keystore_sql.py | [D] backend-test net-db |
| G34 | Streaming de-pseudonymization property test | C7.2 | ADR-005 | privacy/depseudonymizer.py | test_depseudonymizer.py | [D] backend-test |
| G35 | COEP, CORP, CSP, Permissions in the browser | C10 | ADR-008 | infra/caddy/Caddyfile | e2e 05-security, smoke_test.sh | [D] e2e-test net-smoke |
| G36 | Compose lint, smoke, VPN bind | C1.5 | ADR-011 | docker-compose.yml, up.sh | test_compose_policy.py, smoke_test.sh, E14 | [D] net-compose-lint net-smoke net-egress |
| G37 | Voice privacy | C9 | ADR-015, ADR-031 | infra/voice, services/voice | audio_scan.sh, check_bundle_speech.mjs | [D] e2e-scan net-egress frontend-bundle-storage |
| G38 | Proof of redaction and external digest | C7.1 | ADR-019, ADR-023 | privacy/attestation.py, worm_digest.sh | test_attestation.py, worm_test.sh | [D] net-db; [L] L-08 |
| G39 | Budget circuit breaker | C6 | ADR-022 | services/usage/budget.py | usage/test_budget.py, test_chat_sql.py | [D] backend-test net-db |
| G40 | Quarantine vault | C8 | ADR-024 | services/files/vault.py | files/test_vault.py, test_process.py | [D] backend-test net-db |
| G41 | Coding-profile redaction | C7.3 | ADR-018 | privacy/coding_profile.py | redact-eval, test_engine.py | [D] backend-redact-eval backend-test |
| G42 | Dual control lite | C11 | ADR-017 | services/operations | tests/operations, test_operations_sql.py, e2e 14-admin | [D] backend-test net-db e2e-test; [M] M-04 |
| G43 | Build and deploy attestation | Phase 17 D5, R-072 | ADR-025 | attest.sh, deploy.sh, lib/release.sh | tests/infra/deploy_test.sh, test_build_stages.py | [D] supply-chain-prepare supply-chain-deploy-test verify-images |
| GX1 | Trace scan | R-018 | - | check_traces.sh | hygiene/test_checks.sh | [D] traces |
| GX2 | Case collisions | R-045 | - | check_case_collisions.sh | hygiene/test_checks.sh | [D] case-collisions |
| GX3 | Workflow parity | R-050 | - | check_workflow_parity.sh | hygiene/test_checks.sh | [D] parity |
| GX4 | actionlint | R-054 | - | run_actionlint.sh | hygiene/test_checks.sh | [D] actionlint |
| GX5 | gitleaks over the history | R-013 | - | run_gitleaks.sh | hygiene/test_checks.sh | [D] gitleaks |
| GX6 | shellcheck | R-054 | - | run_shellcheck.sh | hygiene/test_checks.sh | [D] shellcheck |
| GX7 | Baseline document | Phase 1 | - | docs/BASELINE.md | check_docs.py | [D] docs |

## Acceptance criteria

| ID | Criterion | Covered by |
| --- | --- | --- |
| A1 | Overhead of the platform | G29 (M-02, M-05 PENDING), Phase 7 |
| A2 | Nothing leaves except through the gateway | G07 (L-03 PENDING) |
| A3 | LOCAL_ONLY sends no packet | G05 (L-06 PENDING) |
| A4 | No plain text at rest | G03 |
| A5 | Coverage | G27 |
| A6 | No secret in logs | G10, G25 |
| A7 | Restore | G24 (V14 PENDING) |
| A8 | Recall and precision of the redactor | G17 |
| A9 | Pictures and instructions in documents | G20 (V11 PENDING), Phase 13 |

## Requirements by phase

What each phase has built. An empty note means that nothing is open.

| Requirement / Gate | Phase | Implementation | Test / check | Notes |
| --- | --- | --- | --- | --- |
| GX1 trace scan | 1 | scripts/check_traces.sh | tests/hygiene/test_checks.sh; CI hygiene | |
| GX2 case collisions | 1 | scripts/check_case_collisions.sh | tests/hygiene/test_checks.sh; CI hygiene | |
| GX3 workflow parity | 1 | scripts/check_workflow_parity.sh | tests/hygiene/test_checks.sh; CI hygiene | |
| GX4 actionlint | 1 | scripts/run_actionlint.sh | CI hygiene | |
| GX5 gitleaks history | 1 | scripts/run_gitleaks.sh, .gitleaks.toml | CI hygiene | |
| GX6 shellcheck | 1 | scripts/run_shellcheck.sh | CI hygiene | |
| GX7 baseline doc | 1 | docs/BASELINE.md | scripts/check_docs.sh | |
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
| G07 / A2 egress allowlist E1-E17 | 3 | docker-compose.yml, infra/egress/, infra/unbound/, infra/nft/pf.nft | tests/net/egress_test.sh (--require-linux in CI); CI net-egress | |
| G22 container hardening | 3 | docker-compose.yml x-hardening, Dockerfiles | scripts/check_hardening.sh; tests/infra/test_compose_policy.py; CI net-hardening | |
| G31 proxy auth + reconciliation (E12, E15) | 3 | infra/egress/squid.conf, scripts/render_secrets.sh, tests/net/reconcile.py | egress_test E12/E15a/E15b; tests/net/test_reconcile.py | |
| G36 compose lint + smoke + VPN bind | 3 | docker-compose.yml, scripts/up.sh, infra/caddy/Caddyfile | scripts/net.sh lint (policy tests), tests/net/smoke_test.sh, egress_test E14 | |
| ADD-06 nft input guard | 3 | infra/nft/pf.nft input_guard | CI net-nft (nft -c, load); scripts/check_nft_persist.sh [L] | |
| ADD-12 policy-as-code | 3 | tests/infra/test_compose_policy.py | CI net-compose-lint | |
| ADD-24 DNS log reconciliation | 3 | infra/unbound/unbound.conf log-queries | egress_test ADD24 | |
| C1.5 subnet preflight | 3 | scripts/preflight_net.sh | tests/infra/test_scripts.sh; scripts/up.sh | |
| D2 secrets and certificates | 3 | scripts/render_secrets.sh, scripts/gen_certs.sh | tests/infra/test_scripts.sh | |
| D1 worker placeholder | 3 | backend/app/workers/main.py | backend/tests/test_worker.py; compose healthcheck | |
| V2 V3 V5 | 3 | docs/verify.md | CI net job | |
| C2 migrations 0001-0006 | 4 | backend/alembic/versions/*, backend/alembic/env.py | tests/db/test_migrations.py (upgrade/downgrade/upgrade, drift); CI net-db | |
| G32 schema drift | 4 | backend/app/db/models.py, app/db/drift.py | tests/db/test_migrations.py; pfctl db-check; CI net-db | |
| D2 engine/session TLS verify-full | 4 | backend/app/db/engine.py | backend/tests/test_db.py; tests/db (real TLS); CI net-db | |
| D2 transaction helper, advisory locks | 4 | backend/app/db/tx.py, app/db/advisory.py | backend/tests/test_db.py; tests/db/test_db_check.py | |
| D2 repository skeletons | 4 | backend/app/db/repositories.py | backend/tests/test_db.py (import + metadata) | |
| D3 pfctl migrate / db-check | 4 | backend/app/cli/main.py | backend/tests/test_cli.py; tests/db/test_db_check.py; CI net-db | |
| D4 health db ok/down | 4 | backend/app/api/v1/health.py, app/main.py | backend/tests/test_health.py; tests/net/smoke_test.sh (db ok) | |
| C2 grants (pf_app insert-only audit) | 4 | migration 0006 | tests/db/test_audit_grants.py; pfctl db-check | |
| Files purge trigger | 4 | migration 0004 | tests/db/test_schema_integrity.py | |
| fk_active_leaf deferrable | 4 | migration 0003 | tests/db/test_active_leaf.py | |
| Conversation cascade / crypto-shred basis | 4 | migration 0001-0006 FKs | tests/db/test_cascade.py | |
| R-068 coverage (enforced) | 4 | scripts/check_coverage.py, scripts/backend.sh coverage | CI backend-coverage | |
| V1 image pins | 1-4 | infra/IMAGES.lock, scripts/verify_images.sh | tests/infra/test_compose_policy.py; CI verify-images | |
| V4 secret file permissions | 3-4 | scripts/render_secrets.sh, scripts/check_secret_files.sh | tests/infra/test_scripts.sh; CI net-db | |
| C3 envelope format, AAD, KEK check | 5 | backend/app/core/crypto/aead.py | tests/core/crypto/test_aead.py (round-trip, tamper, AAD swap, nonce property) | |
| C3 KEK derivation, kek.meta, key ring | 5 | backend/app/core/crypto/keys.py | tests/core/crypto/test_keys.py | |
| C3 key registry, counters, rotation | 5 | backend/app/core/crypto/registry.py, app/db/keystore.py | tests/core/crypto/test_registry.py; tests/crypto/test_keystore_sql.py | |
| C3 chunked file encryption | 5 | backend/app/core/crypto/stream.py | tests/core/crypto/test_stream.py (framing, truncation, reorder) | |
| D3 sealed columns (*_enc bind guard) | 5 | backend/app/core/crypto/columns.py, app/db/pgtypes.py, app/db/models.py | tests/core/crypto/test_sealed_column.py, test_catalogue.py; tests/crypto/test_keystore_sql.py (bind-time refusal) | |
| D2 unlock socket, lock gate, key manager | 5 | backend/app/core/crypto/unlock.py, app/core/lockgate.py, app/main.py | tests/core/crypto/test_unlock.py, test_lockgate.py (socket 0600, 423) | |
| D2 pfctl unlock / init-keys / rekey / rotate | 5 | backend/app/cli/keys.py | tests/core/crypto/test_cli_keys.py; tests/crypto/test_keystore_sql.py (passes on real DB) | |
| G09 AES-GCM + AAD + tamper [D] | 5 | app/core/crypto/aead.py | tests/core/crypto/test_aead.py; CI backend-test | |
| G03 canary scan (A4) [D] | 5 | scripts/canary_scan.sh, tests/crypto/canary_run.py | tests/crypto/test_canary_scan.py; CI net-canary (dump, logs, pg_data) | |
| G08 envelope encryption [D part] | 5 | C3 modules above | CI backend-test, backend-coverage, net-db, net-canary | |
| G11 rotation dry-runs (partial) | 5 | registry.rotate_*, app/db/encrypted.py | tests/core/crypto/test_registry.py; tests/crypto/test_keystore_sql.py | |
| G33 crypto-shred prerequisites | 5 | conversation_keys cascade + registry.forget_conversation | tests/crypto/test_keystore_sql.py (shred); tests/db/test_cascade.py | |
| R-068 crypto coverage 85/75 (D6) | 5 | scripts/check_coverage.py | CI backend-coverage (crypto enforced) | |
| G12 Argon2id + TOTP + lockout [D] | 6 | backend/app/services/auth/{passwords,totp,throttle,recovery,service}.py, infra/models.lock, scripts/fetch_data.sh | backend/tests/test_auth_passwords.py, tests/auth/test_login.py; tests/auth/test_auth_sql.py; CI backend-test, net-db | |
| G13 cookies + CSRF + Origin [D] | 6 | backend/app/api/cookies.py, app/api/deps.py, app/services/auth/{sessions,tokens}.py | backend/tests/auth/test_sessions.py; route audit in test_guards.py | |
| G16 re-auth [D] | 6 | AuthService.reauth / consume_reauth, require_reauth(scope) | backend/tests/auth/test_sessions.py (scope, single use, expiry, no elevation of the old token) | |
| G15 rate limits (part; uploads Phase 12) | 6 | backend/app/core/{ratelimit,bodylimit,client}.py | backend/tests/auth/test_guards.py | |
| C5 auth endpoints | 6 | backend/app/api/v1/auth.py | backend/tests/auth/*; tests/auth/test_auth_sql.py | |
| D1 auth storage | 6 | backend/app/services/auth/store.py (contract), app/db/authstore.py | tests/auth/test_auth_sql.py (single-use races, atomic counters) | |
| D2 audit chain, pfctl audit verify | 6 | backend/app/services/audit.py, app/db/auditlog.py, app/cli/admin.py | backend/tests/test_audit_chain.py; tests/auth/test_auth_sql.py (80 parallel appends, tampering, checkpoint) | |
| D2 key events audited | 6 | backend/app/cli/keys.py, KeyManager.on_unlocked | backend/tests/auth/test_cli_admin.py | |
| D3 pfctl admin bootstrap / totp-reset / unlock-account, RB-06 | 6 | backend/app/cli/admin.py, docs/runbooks/rb-06-totp-reset.md | backend/tests/auth/test_cli_admin.py; tests/auth/test_auth_sql.py | |
| R-068 auth coverage 85/75 | 6 | scripts/check_coverage.py | CI backend-coverage (auth enforced) | |
| D1 providers: interface, mock, local stub, retry | 7 | backend/app/services/providers/{base,mock,local,retry}.py | backend/tests/providers/test_mock_and_retry.py | |
| C12 OpenAI adapter, V9 fixtures | 7 | backend/app/services/providers/openai_adapter.py | backend/tests/providers/test_openai_adapter.py; [M] scripts/contract_openai.sh (M-01) | |
| G06 store=false on every call [D] | 7 | openai_adapter.py, core/config.py (OPENAI_STORE_NOT_FALSE) | test_openai_adapter.py (exact request bodies of both flavors); tests/test_config.py | |
| D1 model profiles, pfctl models | 7 | backend/app/services/providers/registry.py, app/db/profilestore.py, app/cli/ops.py | backend/tests/usage/test_ops_cli.py; tests/chat/test_chat_sql.py | |
| G04 (part) router skeleton, external provider refused | 7 | backend/app/services/router/policy.py | test_ops_cli.py (test_route_policy); tests/chat/test_messages.py (LOCAL_ONLY) | |
| C6 state machine | 7 | backend/app/services/chat/states.py | backend/tests/chat/test_states.py (all 81 pairs, random walks); test_chat_sql.py (race) | |
| A-ST1..A-ST4 streaming [D] | 7 | backend/app/services/chat/{orchestrator,events,service}.py, app/api/sse.py | backend/tests/chat/test_streaming.py (cancel, resume, backpressure, limits, property test); test_chat_sql.py (HTTP disconnect, locks, pool) | |
| C6 idempotency, branching, context | 7 | backend/app/services/chat/{service,tree,context}.py | backend/tests/chat/test_messages.py; test_chat_sql.py | |
| G39 budget circuit breaker [D], RB-11 | 7 | backend/app/services/usage/budget.py, app/db/budgetstore.py | backend/tests/usage/test_budget.py; chat_api/test_routes.py (re-auth); test_chat_sql.py (row locks, pfctl) | |
| C5 models, conversations, messages, search, usage routes | 7 | backend/app/api/v1/{chat,usage}.py, app/db/chatstore.py | backend/tests/chat_api/test_routes.py; route audit in tests/auth/test_guards.py | |
| ADD-09 startup self-test, /admin/health | 7 | backend/app/services/selftest.py, app/api/v1/admin.py | backend/tests/chat_api/test_selftest.py; test_chat_sql.py | |
| A1 platform overhead [D bounds] | 7 | tests/load/overhead_bench.py | CI net-db; strict bounds M-02 | |
| D1 SPA structure, generated client (ADD-17), CSRF, no tokens in web storage | 8 | frontend/src/, scripts/gen_client.{sh,py}, frontend/src/lib/{csrf,storage}.ts | gen_client.sh --check; csrf.test.ts, storage.test.ts; eslint rule; scripts/check_bundle_storage.mjs; e2e 01-auth | |
| D2 Trusted Types default policy (KG-032) | 8 | frontend/src/app/tt.ts | frontend/tests/trusted-types.test.ts; e2e 05-security (real sinks) | |
| D3 login, TOTP, recovery, enrollment, chat, settings, locked page | 8 | frontend/src/features/, frontend/src/components/{LockedGate,ReauthForm}.tsx, frontend/src/lib/{sse,qr,branches.ts} | qr.test.ts, sse-parser.test.ts, sse-stream.test.ts, branches.test.ts; e2e 01-auth, 02-chat, 03-sessions, 08-locked | |
| D4 markdown rendering, ADD-29 XSS corpus | 8 | frontend/src/components/Markdown.tsx, frontend/src/lib/markdown/ | markdown-sanitize.test.tsx; e2e 04-xss (tests/corpora/markdown_xss.json) | |
| D5 fa/en catalogs, RTL, themes, ADD-28 accessibility | 8 | frontend/src/i18n/, frontend/src/index.css, frontend/src/hooks/useShortcuts.ts | i18n-parity.test.ts; e2e 06-a11y (axe), 07-rtl | |
| D6 PWA shell | 8 | frontend/public/{sw.js,manifest.webmanifest} | e2e 09-sw | |
| D7/D8 e2e harness and CI job | 8 | scripts/e2e.sh, docker-compose.e2e.yml, tests/e2e/ | CI job e2e | |
| G14 (CSP/XSS part), G35 (part) | 8 | infra/caddy/Caddyfile, tests/e2e/helpers/test.ts | every e2e test fails on a CSP or Trusted Types violation; 05-security (headers, guard self-test) | ZAP: G14, step e2e-zap |
| C7 detection layers, normalization, overlap rules | 9 | backend/app/services/privacy/{normalize,engine,ruleset}.py, detectors/, rules/*.yaml | backend/tests/privacy/test_{normalize,signatures,layers,persian,ner,engine,ruleset}.py | |
| C7 masking of class S and class P (map: Phase 10) | 9 | backend/app/services/privacy/masker.py | test_engine.py (idempotence, no secret in the output, stable placeholders) | |
| C7 fail-closed on error or 2 s timeout | 9 | backend/app/services/privacy/pool.py | test_pool.py | routes: Phase 10 |
| C7.3 coding profile, G41 | 9 | backend/app/services/privacy/coding_profile.py | test_engine.py; redact-eval (code_corpus) | |
| C7.4 honeytokens (generation) | 9 | backend/app/services/privacy/honeytokens.py | test_honeytokens.py | canary: ADD-20 |
| A8/G17 recall and precision, G18 Persian identifiers, ADD-23 | 9 | backend/app/services/privacy/evaluation.py, app/cli/privacy.py, tests/corpora/{generate.py,baseline.json} | CI step backend-redact-eval; test_evaluation.py | |
| ADD-22 ReDoS gate | 9 | backend/app/services/privacy/rules/*.yaml | test_redos.py | |
| ADD-19 mutation testing | 9 | scripts/mutation.{sh,py}, .github/workflows/nightly.yml | docs/verify.md, Phase 9 notes | nightly.yml, both packages since Phase 17 |
| D6 log scrubber on the shared rules | 9 | backend/app/core/logging.py | backend/tests/test_logging.py | |
| D1 ingress masking, privacy.report | 10 | backend/app/services/privacy/redaction.py, app/services/chat/{service,conversations,orchestrator}.py | tests/chat/test_privacy_path.py (backend), test_privacy_sql.py (no table holds a secret) | further inputs: KG-036 |
| C7 class P map, history re-pseudonymization | 10 | backend/app/services/privacy/pseudonyms.py, app/db/pseudonymstore.py | test_pseudonyms.py, test_gateway.py, test_privacy_sql.py (parallel processes) | |
| G04 three-level policy, fail-closed; G05 (code part) | 10 | backend/app/services/router/policy.py, app/services/providers/registry.py, app/services/privacy/gateway.py | backend/tests/router/test_policy.py (tripwire), test_gateway.py (forced router bug), test_privacy_path.py | network capture A3: Phase 11 |
| G19 exact preview == payload | 10 | ChatService.preview, GET /messages/{id}/egress-preview | test_privacy_path.py, test_privacy_sql.py, e2e 10-privacy (hash of the shown text) | |
| G21 egress audit without content, C7.1, G38 (attestation part) | 10 | backend/app/services/privacy/attestation.py, app/db/egressaudit.py, pfctl audit verify | test_attestation.py, test_privacy_sql.py (tampering, parallel appends, purge) | WORM digest: Phase 16; KG-037 |
| G31 reconciliation as a job (DEV-13) | 10 | scripts/reconcile.sh, infra/postgres/init.sql (pf_readonly) | tests/net/reconcile_test.sh | KG-038 |
| D3b approvals framework | 10 | backend/app/services/privacy/approvals.py, app/db/approvalstore.py | test_approvals.py, test_privacy_sql.py (single use under parallel requests) | routes and images: Phase 12 |
| G34, C7.2 de-pseudonymization | 10 | backend/app/services/privacy/depseudonymizer.py | test_depseudonymizer.py (every split, random splits, hold time, end/error), test_privacy_path.py (cancel) | |
| CH-10 redactor crash or timeout | 10 | backend/app/services/privacy/{redaction,pool}.py | test_redaction.py, test_privacy_path.py (zero sends, nothing stored) | |
| C7.4 honeytoken canary (ADD-20) | 10 | tests/privacy/nightly_canary.py, BudgetService.open_circuit | scripts/net.sh db; tests/chat/test_canary.py (planted leak) | also nightly.yml since Phase 17 |
| C7.5 shadow redactor (ADR-021) | 10 | backend/app/services/privacy/shadow.py | test_shadow.py | off by default |
| D8 privacy UI | 10 | frontend/src/features/chat/{PrivacyBanner,PreviewDrawer,SensitivitySwitch}.tsx, features/egress/EgressAuditPage.tsx | frontend/tests/privacy.test.tsx, e2e 10-privacy | |
| D1 FULL profile, model download (G23 partial) | 11 | docker-compose.yml, docker-compose.maintenance.yml, infra/ollama, scripts/fetch_models.sh, RB-07 | tests/infra/test_full_profile_policy.py | download on a host: L-07 |
| D2 local provider | 11 | backend/app/services/providers/local.py, pfctl models check | backend/tests/providers/test_local.py, tests/usage/test_ops_cli.py | |
| D3 benchmark of candidate models | 11 | scripts/bench_local.py | none (run by the owner) | the owner chooses the models |
| D4 local-first titles and summaries | 11 | backend/app/services/chat/jobs.py, service.py | backend/tests/chat/test_jobs.py | KG-040 |
| A3, G05 LOCAL_ONLY emits nothing | 11 | tests/net/local_only_capture.sh, local_only_scenarios.py, docker-compose.local-only.yml | CI job local-only | real host: L-06 |
| CH-5 local model absent; E6/E16 for ollama | 11 | backend/app/services/providers/local.py | tests/net/local_only_capture.sh, test_jobs.py | |
| D1 upload, signed URL, delete; G15 (upload limits, bombs) | 12 | backend/app/api/v1/files.py, app/services/files/{service,signing,validate,detect}.py | backend/tests/files/{test_service,test_signing,test_validate,test_documents}.py, e2e 11-files | |
| D2 worker queue and sandbox | 12 | backend/app/workers/{queue,sandbox,rlimit,task}.py | backend/tests/files/{test_queue,test_sandbox}.py | |
| G40 quarantine vault (D3) | 12 | backend/app/services/files/vault.py, app/workers/{process,purge}.py | backend/tests/files/{test_vault,test_process}.py; tests/chat/test_files_sql.py | |
| CH-6 worker killed during OCR | 12 | backend/app/workers/queue.py | tests/chat/test_files_sql.py (SIGKILL of a real process) | |
| G20 sanitized images (D3, D4, D5) | 12 | backend/app/services/files/images.py, app/workers/{imagetask,ocr}.py | backend/tests/files/test_images.py; scripts/ocr_eval.sh (part in CI, all in nightly.yml) | V11 PENDING; KG-044 |
| G20 approval bound to the hash (D7) | 12 | backend/app/services/chat/decisions.py, app/api/v1/approvals.py, app/services/privacy/gateway.py, app/services/providers/base.py | backend/tests/chat/test_attachments.py, tests/privacy/test_approvals.py, tests/providers/test_openai_adapter.py; e2e 11-files | |
| D6 documents, D10 prompt injection | 12 | backend/app/services/files/{documents,chunking,attachments}.py | backend/tests/files/test_documents.py, tests/chat/test_injection.py (tests/corpora/gen_injection.py) | embedding: Phase 13 |
| D8 files in the UI | 12 | frontend/src/features/chat/{Attachments,ApprovalCard}.tsx, hooks/useAttachments.ts, lib/files.ts | frontend/tests/files.test.tsx, e2e 11-files | |
| G33 purge (D9) | 12 | backend/app/services/files/purge.py, POST /admin/purge, pfctl purge-conversation | tests/chat/test_files_sql.py; e2e 11-files | lexical index: Phase 13 |
| A3 with images | 12 | tests/net/local_only_scenarios.py (image_text, image_original) | CI job local-only | real host: L-06 |
| D1 embedding model (ADR-030) | 13 | backend/app/services/rag/embedding.py, app/workers/{encoder,embedhost,embed,splitmodel}.py, scripts/{fetch_models,rag_eval}.sh | backend/tests/rag/{test_embedding,test_splitmodel}.py, tests/chat/test_rag_sql.py; nightly.yml job embedding | KG-046 |
| D2 lexical index, V13 (ADR-029) | 13 | backend/app/services/rag/{analyzer,lexical,index}.py | backend/tests/rag/{test_analyzer,test_lexical,test_retrieval}.py; scripts/bench_lexical.py | |
| D3 hybrid retrieval, citations, Recall@6 | 13 | backend/app/services/rag/retrieval.py, app/services/chat/service.py | backend/tests/rag/{test_retrieval,test_golden}.py, tests/chat/test_grounding.py; scripts/rag_eval.sh (nightly) | own documents: M-03 |
| D4 memory | 13 | backend/app/services/rag/memory.py, app/api/v1/memory.py | backend/tests/rag/test_memory.py, tests/chat_api/test_memory_routes.py; e2e 12-library | |
| D5 projects, sensitivity floor | 13 | backend/app/services/projects/, app/api/v1/projects.py, app/services/chat/conversations.py | backend/tests/projects/test_projects.py, tests/chat/test_projects_sql.py; e2e 12-library | |
| D6 repository import, coding mode | 13 | backend/app/services/files/repository.py, app/workers/repotask.py | backend/tests/files/test_repository.py, tests/chat/test_projects_sql.py; e2e 12-library | |
| D7 Temporary Chat gate | 13 | backend/app/services/temporary/, app/workers/tempfiles.py, frontend/src/features/chat/temporary.ts | backend/tests/temporary/, tests/chat/test_temporary_sql.py; e2e 12-library | |
| D8 search in titles and messages | 13 | backend/app/services/rag/index.py, GET /search | tests/chat/test_rag_sql.py | |
| D9 pages for memory, documents, projects; citations and diffs | 13 | frontend/src/features/library/, components/CodeBlock.tsx, lib/citations.ts | frontend/tests/library.test.tsx, e2e 06-a11y, 12-library | |
| A9 injection_50 through retrieval | 13 | backend/app/services/rag/retrieval.py (ground), app/services/files/attachments.py (wrap) | backend/tests/chat/{test_injection,test_grounding}.py | |
| G33 purge of index and vectors; G03 with projects and documents | 13 | backend/app/services/rag/index.py, tests/crypto/canary_run.py | tests/chat/test_rag_sql.py, scripts/canary_scan.sh | |
| D1 services stt and tts, profile voice (ADR-031) | 14 | infra/voice/, docker-compose.yml, scripts/fetch_models.sh, infra/models.lock | tests/infra/test_voice_profile_policy.py, tests/net/{test_voice_services,voice_image_check}.py; CI net-voice | |
| D2 POST /voice/transcribe and /voice/speak, masking | 14 | backend/app/services/voice/, app/api/v1/voice.py | backend/tests/voice/, tests/chat/test_voice_sql.py | |
| D3 glossary as prompt, language auto/fa | 14 | backend/app/services/voice/glossary.py, app/db/settingsstore.py | backend/tests/voice/test_routes.py, tests/chat/test_voice_sql.py | editor: Phase 15 D6 |
| D4 dictation and read-aloud in the chat, local voices only | 14 | frontend/src/lib/voice/, hooks/useDictation.ts, features/chat/{DictationButton,ReadAloudButton}.tsx | frontend/tests/voice.test.ts, e2e 13-voice | own browsers: V10 |
| D4 no browser speech recognition in the bundle | 14 | scripts/check_bundle_speech.mjs | frontend/tests/bundle-speech.test.ts; CI bundle-test | |
| D5 benchmarks | 14 | scripts/{bench_stt.py,voice_eval.sh} | tests/net/test_bench_stt.py (plumbing); nightly.yml job voice | V-A1, V-A2 |
| G37, V-A4 no sound is stored | 14 | scripts/audio_scan.sh, tests/net/audio_scan.py | tests/net/test_audio_scan.py; CI e2e-scan | |
| E16 for stt and tts | 14 | docker-compose.yml (net_voice) | tests/net/egress_test.sh --require-voice; CI net-egress | |
| D1 log fields, scrubber, rotation | 15 | backend/app/core/{logging,middleware}.py, scripts/rotate_logs.sh, docs/operations.md | backend/tests/test_logging.py, tests/net/reconcile_test.sh | |
| G25, A6 no value of the browser suite in a log | 15 | scripts/log_canary.sh, tests/net/log_canary.py | e2e 15-log-canary, tests/net/test_log_canary.py; CI e2e-scan | |
| D2 /metrics on the internal network | 15 | backend/app/core/metrics.py, app/api/metrics.py, app/services/observability/metrics.py, app/workers/metrics.py | backend/tests/observability/test_metrics.py, tests/net/smoke_test.sh, e2e 05-security | |
| D2 Prometheus, Loki, Grafana (FULL) | 15 | docker-compose.yml, infra/observability/, scripts/ship_logs.sh | tests/infra/test_observability_policy.py, tests/net/{test_push_logs.py,observe_test.sh}; CI net-observe | KG-049 |
| D3, G26 alerts | 15 | backend/app/services/observability/, app/cli/alerts.py, scripts/alerts.sh | backend/tests/observability/test_alerts.py (one simulation per alert), tests/chat/test_alerts_sql.py, tests/net/alerts_test.sh | backup and drill: scripts in Phase 16 |
| D4 usage, budget and quota | 15 | backend/app/api/v1/usage.py, app/services/usage/{periods,budget}.py, frontend/src/features/usage/ | tests/chat/test_settings_sql.py, frontend/tests/admin.test.tsx, e2e 14-admin | |
| D5 retention with checkpoints | 15 | backend/app/cli/retention.py, app/db/retention.py, app/workers/purge.py | tests/chat/test_retention_sql.py, backend/tests/observability/test_retention.py; CI net-db | |
| D6 system page, privacy settings | 15 | frontend/src/features/{system,settings}/, backend/app/services/usersettings.py | frontend/tests/admin.test.tsx, backend/tests/chat_api/test_settings_routes.py, e2e 14-admin | |
| G21 (re-run) | 15 | backend/app/services/privacy/gateway.py | backend/tests/privacy/test_gateway.py, tests/chat/test_privacy_sql.py | |
| D1 backup, WAL, retention, second copy | 16 | scripts/backup/{init,backup,wal,policy,offsite}.sh, scripts/lib/backup.sh, infra/postgres/backup.sh, docker-compose.backup.yml | tests/infra/test_backup_policy.py, tests/net/restore_test.sh; CI restore-drill | OD-9 open |
| D2 escrow, warning until it is confirmed | 16 | scripts/backup/escrow.sh, frontend/src/features/system/EscrowWarning.tsx, RB-10 | tests/net/restore_test.sh (typing error, wrong password, wrong KEK), frontend/tests/admin.test.tsx, e2e 14-admin | OD-11 open |
| D3, G24, ADD-30 restore drill | 16 | scripts/restore_drill.sh, scripts/backup/restore.sh, docker-compose.drill.yml, backend/app/services/restorecheck.py | tests/net/restore_test.sh, backend/tests/export/test_restorecheck.py; CI restore-drill | real hardware: V14 |
| D4 export and import | 16 | backend/app/services/export/, app/cli/export.py, app/api/v1/export.py | backend/tests/export/, backend/tests/operations/test_export_route.py, tests/chat/test_export_sql.py, tests/net/{age_image_check.py,restore_test.sh} | |
| D5, G42 dual control and break-glass | 16 | backend/app/services/operations/, app/cli/operations.py, app/api/v1/operations.py, frontend/src/features/system/Operations.tsx | backend/tests/operations/, tests/chat/test_operations_sql.py, e2e 14-admin | own offline key: M-04 |
| D6, G38 external digest | 16 | scripts/worm_digest.sh, backend/app/services/heads.py, app/db/auditheads.py | backend/tests/observability/test_heads.py, tests/chat/test_heads_sql.py, tests/net/worm_test.sh; CI net-db | real host: L-08 |
| D7 runbooks | 16 | docs/runbooks/ RB-03, RB-04, RB-05, RB-09, RB-10, RB-11, RB-12 | read against the scripts | |
| G11 rotation and escrow drill | 16 | scripts/rotate_kek.sh, scripts/backup/escrow.sh | tests/net/restore_test.sh; CI restore-drill | own escrow: M-04 |
| D1 scans: ZAP, Semgrep, Bandit, Trivy (images), Grype | 17 | scripts/{run_semgrep,run_trivy,e2e,attest,backend}.sh, infra/semgrep/, infra/zap/ | a positive control for every Semgrep rule; CI semgrep, bandit, e2e-zap, supply-chain-trivy, supply-chain-grype | |
| D1 fuzzing of parsers, redactor and stream parser | 17 | scripts/fuzz.sh, tests/fuzz/, frontend/tests/sse-fuzz.test.ts | CI fuzz, frontend-test; nightly.yml job fuzz | Hypothesis instead of Atheris: KG-053 |
| D2, G28 chaos CH-1 to CH-11 | 17 | backend/app/core/errors.py, app/services/chat/service.py, app/workers/queue.py, app/services/files/vault.py | tests/chaos/chaos_test.sh; backend/tests/test_environment_errors.py, files/test_queue.py, chat/test_streaming.py | |
| D3, G29 load and soak, ADD-26 | 17 | scripts/load.sh, tests/load/{streams.js,target.py,evaluate.py} | CI net-load; nightly.yml job soak; tests/infra/test_release_report.py | release bounds: M-05, M-06 |
| D4 mutation score of privacy and crypto, ADD-19 | 17 | scripts/mutation.{sh,py} | nightly.yml job mutation | |
| D4 accessibility, ReDoS, coverage, drift | 8, 9, 4 | see the phases | CI e2e-test (06-a11y), backend-test (test_redos.py), backend-coverage, backend-openapi, net-db | |
| D5, G43 attestation, SBOMs, deploy.sh, ADD-15 | 17 | scripts/{attest,deploy}.sh, scripts/lib/release.sh | tests/infra/deploy_test.sh (16 refusals) | own key: M-07 |
| D5, ADD-13 separate download stages, reproducibility report | 17 | Dockerfiles, scripts/repro_report.sh | tests/infra/test_build_stages.py; nightly.yml job reports | |
| D6 report of all gates | 17 | scripts/check_all.{sh,py}, scripts/gates.txt | tests/infra/test_release_report.py; CI release-gate | |
| D7 nightly workflow, ADD-20 | 17 | .github/workflows/nightly.yml, scripts/{deps_report,image_freshness}.sh | actionlint | |
| D8 owner verification pack | 17 | docs/OWNER_VERIFICATION.md | scripts/check_docs.py | |
| D9 release candidate | 17 | VERSION, CHANGELOG.md | scripts/check_docs.py | v1.0.0 is the act of the owner |
| D10, G30 documentation and licenses | 17 | scripts/check_docs.{sh,py}, scripts/deps_report.sh | CI docs, traces; nightly.yml job reports | |
| A one-command startup, local model as the default | 18 | scripts/start.sh, backend/app/services/providers/registry.py (default_profile) | tests/infra/test_scripts.sh, backend/tests/chat/test_messages.py | model: OD-2; KG-056 |
| B dashboard and gallery | 18 | frontend/src/features/dashboard/, features/library/FilesPage.tsx, GET /files, GET /models (active_id) | frontend/tests/dashboard.test.tsx, backend/tests/files/test_service.py, tests/chat/test_files_sql.py, e2e 16-daily-use | |
| C resumed conversations | 18 | frontend/src/features/chat/ChatPage.tsx | e2e 16-daily-use | |
| D mark of attached files | 18 | frontend/src/features/chat/{Attachments,MessageList}.tsx, app/services/chat/conversations.py | frontend/tests/dashboard.test.tsx, backend/tests/chat_api/test_temporary_routes.py, e2e 11-files, 16-daily-use | |
| E dictation while the button is pressed | 18 | frontend/src/features/chat/DictationButton.tsx | e2e 13-voice | |
