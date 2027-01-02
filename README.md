# PrivateForge

PrivateForge is a single-owner, self-hosted, chat-style assistant web app (PWA)
for one technical owner. It talks to the OpenAI API and to local models. All
persistent data (database, files, embeddings, logs, backups) stays local and
encrypted. A Privacy Gateway reduces what leaves to OpenAI, and a LOCAL_ONLY mode
makes outbound transmission technically impossible.

## Data boundary

Text/images sent to OpenAI leave the system and are processed on OpenAI servers. No architecture changes that. PrivateForge (a) keeps all persistent storage local and encrypted, with no third-party SaaS; (b) reduces leakage with the Privacy Gateway (irreversible masking of secrets, reversible pseudonymization of PII, three sensitivity levels, hash-bound image approval); (c) offers LOCAL_ONLY, where outbound transmission is impossible by design; (d) leaves OpenAI-side retention to the owner's account settings, which the owner must check; the application always sends store=false. Anything that must never leave (keys, passwords, tokens, customer data, identity data) must be handled in LOCAL_ONLY conversations. Governing principle: FAIL-CLOSED. Any doubt or error means nothing is sent outside.

## Repository layout

The layout is created progressively, phase by phase (see `docs/progress.md`).

```
AGENT_DIRECTIVE.txt     development directive (single source of requirements)
README.md  Makefile  .gitignore  .gitattributes  .editorconfig
.python-version  .nvmrc  .gitleaks.toml
.github/workflows/      CI (every push) and nightly.yml (long checks)
docs/                   baseline, progress, verify, ADRs, runbooks, registers
docker-compose.yml      CORE stack (caddy, backend, worker, postgres, egress-gateway, unbound)
.env.example            non-secret compose settings (PF_VPN_BIND_IP, PF_DOMAIN, PF_VPN_IFACE)
infra/                  IMAGES.lock; caddy/, egress/ (squid), unbound/, postgres/, nft/, voice/
scripts/                hygiene checks, ci_local.sh, git-hooks/
tests/hygiene/          self-tests of the hygiene checks
tests/infra/            compose policy tests, infrastructure script self-tests
tests/net/              egress (E1-E17), smoke, reconciliation tool
tests/chaos/            one failure after the other on a real stack (CH-1 to CH-11)
tests/load/ tests/fuzz/ load and soak test; fuzzing of the parsers
backend/                FastAPI app (app/), tests/, hashed requirements*.txt
frontend/               Vite + React + TypeScript SPA, package-lock.json
```

## Toolchains

Python (`.python-version`) and Node (`.nvmrc`) run inside digest-pinned containers
(`infra/IMAGES.lock`) both locally and in CI, so versions are identical on every
machine. Virtual environments live in `.cache/ci/` (ignored). Python dependencies
are locked with hashes by `scripts/lock.sh` and installed with `--require-hashes`;
Node dependencies are installed with `npm ci` from `frontend/package-lock.json`.

```
make backend     # install, ruff, mypy, pytest + coverage report
make frontend    # npm ci, eslint, tsc, vitest, build, dist CSP check
make audit       # pip-audit, npm audit, trivy
make lock        # regenerate backend/requirements*.txt
```

## Local CI

`scripts/ci_local.sh` runs the same steps as the CI workflow, in a fresh clone of
the current commit (uncommitted changes are not included). Requirements: git,
bash, Docker (pinned tool containers are pulled by digest).

```
make ci          # scripts/ci_local.sh (mirror of CI, fresh clone)
make hygiene     # hygiene checks on the working copy
make lint        # shellcheck + actionlint (pinned containers)
make test        # hygiene self-tests, backend and frontend tests
```

`scripts/verify_tools.sh` prints local tool versions and fails if a pinned
version (`.nvmrc`, `.python-version`, `infra/IMAGES.lock`) differs.

## Git hooks

Install the pre-commit hook once per clone:

```
git config core.hooksPath scripts/git-hooks
```

The hook runs the trace scan and gitleaks on staged changes plus the hygiene
checks and linters. It must never be bypassed.

Copyright (c) Amin Azimi. All rights reserved.

## Phase 18 - Daily Use Foundation

- **One-command startup** — Run `scripts/start.sh`. With Docker running, it builds the
  frontend if needed, generates missing secrets and certificates, and starts the Core
  stack. It prints the HTTPS address (by default `https://127.0.0.1`) and stop command.
- **Dashboard** — Open `/dashboard` to see the default mode for new conversations, the
  active model, and whether the backend is reachable. The dashboard opens the chat or,
  when uploads exist, the file and image gallery.
- **Conversation persistence** — Saved conversations load their messages and show a
  resumption notice when reopened. The next question uses the saved context.
- **File attachment** — Attach a file or image from the chat composer. Uploads use the
  existing file storage, and the chat shows their status and attachment count.
- **Voice input** — Hold the microphone button to speak, then release it to send the
  recording to the local speech-to-text service. Review the transcript in the composer
  before sending. With the keyboard, activate the button once to start and again to stop.
  Dictation requires the existing voice services (see [the voice runbook](docs/runbooks/rb-13-voice-failure.md)).

## Daily Use

With Docker running, run `scripts/start.sh` and open the HTTPS address once the
script reports that the stack is ready. Run the same command again whenever you
need to start the stack.

A recovery point is a completed reply in a saved conversation. Restoring it
makes that branch active again, including its prompts, code snippets, and chat
history in the local PostgreSQL volume. The dashboard lists up to 20 points,
newest first. Select **Restore** beside a point and confirm to open its saved
branch.

From the stack host, use your account UUID from `GET /api/v1/auth/me` and set the
bind IP to the value printed by the start script. List the points, then use the
chosen point ID and answer the confirmation prompt:

```sh
export PF_VPN_BIND_IP=127.0.0.1
docker compose --profile core exec backend python -m app.cli.main recovery list USER_ID
docker compose --profile core exec backend python -m app.cli.main recovery restore USER_ID POINT_ID
```

## Phase 19 - Recovery and session usage

With a signed-in session, use `GET /api/v1/recovery?limit=10` and
`POST /api/v1/recovery/POINT_ID/restore` with the CSRF header. Reopen or refresh the
conversation using the returned conversation ID. The restored branch becomes active
without calling a model. Recovery points follow the saved conversation's retention.

`GET /api/v1/usage/session` returns the signed-in session's settled chat input and
output tokens since the backend started, plus current resident memory for the shared
backend process in bytes. Token counts are kept in process memory.

## Running the stack (CORE profile)

Only caddy publishes a port: `${PF_VPN_BIND_IP}:443`. The backend reaches the
internet only through the egress gateway (Squid, `api.openai.com` only), whose
resolver is Unbound (DNS over TLS). On a Linux host `infra/nft/pf.nft` adds the
host firewall (see `docs/runbooks/rb-07-egress-maintenance.md`).

```
export PF_VPN_BIND_IP=127.0.0.1     # DEV; never 0.0.0.0
scripts/frontend.sh install && scripts/frontend.sh build
scripts/up.sh                       # preflight, secrets, certificates, compose up --wait
tests/net/egress_test.sh            # E1-E17 (SKIP-DEV for nft checks on macOS)
tests/net/smoke_test.sh             # headers, CSP, API through the published port
scripts/check_hardening.sh          # docker inspect hardening checks
docker compose --profile core down
```

Secrets are generated into `run/secrets/` and certificates into `run/certs/`
(both ignored by git, never printed). The internal CA is `run/certs/ca.pem`.

On the production host a release starts with `scripts/deploy.sh`, which accepts only what the owner has
signed (`docs/runbooks/rb-03-deploy-rollback.md`). What the owner has to check before `v1.0.0` is in
`docs/OWNER_VERIFICATION.md`, and what stays as a risk is in `docs/threat-model.md`. The version is in
`VERSION`, the changes are in `CHANGELOG.md`.

Dictation and reading aloud need the profile `voice`, which works without any network; see
`docs/runbooks/rb-13-voice-failure.md` section 1.

## Author

Amin Azimi  
December 2026  
Version 1.0  
Germany  

PrivateForge is a self-hosted, privacy-first language model built for personal use. It is not a cloud AI service, not a multi-tenant platform, and not a general-purpose public chatbot.  

It runs entirely on the owner’s own machine (or private infrastructure) using Docker Compose. All prompts, generations, tokens, embeddings, keys, and application data remain inside the local system. No data is sent to external AI providers, logging services, or third parties.  

PrivateForge does not offer team collaboration, public sharing, or internet-facing multi-user access by design. Its sole purpose is to give the owner a local alternative to commercial language models.  

I built PrivateForge because I use AI heavily every day for coding, debugging, architecture design, and almost every technical task. Commercial services require sending prompts, code, and sensitive context to external servers. I needed a system where every interaction stays on my own hardware, under my full control, with the highest possible level of privacy and security.  

PrivateForge exists so that intensive AI work can continue without ever leaving the owner’s own environment.
