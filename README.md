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

## Daily start

```
scripts/start.sh
```

The script checks that Docker is running, builds the frontend when `frontend/dist` is missing or older than
its sources, creates secrets and certificates when there are none, starts the CORE stack
(`docker compose --profile core up -d --wait` through `scripts/up.sh`), applies database migrations and starts
the local model server. At the end it prints the address, https://127.0.0.1, and the command that stops the
stack. All data stays when it stops.

- **Model**: the newest installed local model answers, unless the profile `Local` is enabled already. The script
  downloads none. Install one with `PF_VPN_BIND_IP=127.0.0.1 scripts/fetch_models.sh --local-model <name>`, then
  run the script again.
- **First start**: the script prints the commands that create the keys and the owner account.
- **Dictation** needs the voice services as well (`docs/runbooks/rb-13-voice-failure.md` section 1).

## Phase 18 - Daily Use Foundation

- **One-command startup**: `scripts/start.sh`, see above. Conversations without a chosen model use the profile
  `Fast`, or the local model while `Fast` is disabled, which is the default.
- **Dashboard** (`/dashboard`): mode of new conversations (LOCAL_ONLY or Privacy Gateway), active model, whether
  the backend answers, and buttons for the chat and, once there are files, for the gallery (`/files`).
- **Conversation persistence**: every conversation is saved encrypted while it is written. Opening one again
  shows its messages and a note that it was resumed, and the next question is sent with that context. Temporary
  chats are never saved.
- **File attachment**: files and images are attached in the chat and stored in the encrypted file storage. The
  composer shows their state, and the question shows how many were attached.
- **Voice input**: hold the microphone button, speak, let go. The local speech-to-text service writes the text
  into the input field, where it can be changed before it is sent. With the keyboard, one press starts and the
  next one stops.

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
