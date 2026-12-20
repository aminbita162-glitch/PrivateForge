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
.github/workflows/      CI (jobs: hygiene, all-green)
docs/                   baseline, progress, verify, ADRs, runbooks, registers
infra/                  IMAGES.lock (pinned container digests); later infra files
scripts/                hygiene checks, ci_local.sh, git-hooks/
tests/hygiene/          self-tests of the hygiene checks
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
