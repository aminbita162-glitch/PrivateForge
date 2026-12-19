# Baseline inventory (Phase 1)

Facts recorded on 2026-12-19 at the start of Phase 1, before any change.
Base commit: `88bc119` (main == origin/main).

## Repository

- Remote: `origin https://github.com/aminbita162-glitch/PrivateForge.git` (fetch and push).
- Branches: `main` only. Tags: none.
- Working tree clean; latest main CI run (workflow "CI", run 50546555049) succeeded.

History (`git log --oneline -n 20`):

```
88bc119 chore: update AGENT_DIRECTIVE.txt with full v1.0 specification
b9770f0 ci: add initial GitHub Actions workflow
7330d4e Merge branch 'main' of https://github.com/aminbita162-glitch/PrivateForge
58eca5d chore: add initial AGENT_DIRECTIVE.txt
5cfeff6 Initial commit
```

Tracked files (`git ls-files -s`), all LF in index and working tree:

```
100644 .gitattributes
100644 .github/workflows/ci.yml
100644 AGENT_DIRECTIVE.txt
```

Root listing: `.git/`, `.gitattributes`, `.github/`, `AGENT_DIRECTIVE.txt`.

## Nested PrivateForge/ directory

The directive's precondition lists a nested `PrivateForge/` directory. It does not
exist: not on disk, not in `git ls-files`, and no commit in the history touches
that path. The owner confirmed it was intentionally removed. It must not be
created or restored, and no ignore or scan exclusion is added for it.

## Owner-created files at start

`.gitattributes`:

```
# Auto detect text files and perform LF normalization
* text=auto
```

`.github/workflows/ci.yml` (replaced in Phase 1, name "CI" kept):

```
name: CI
on: [push, pull_request]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Basic check
        run: echo "CI active for PrivateForge"
```

## Development machine

- macOS 26.7.2 (build 25G332), Apple Silicon (arm64).
- Docker Desktop: engine 29.5.3, linux/aarch64 VM.

## Tool versions

| Tool | Version | Source |
| --- | --- | --- |
| git | 2.54.0 (Apple Git-157) | present |
| docker | 29.5.3 | present (Docker Desktop) |
| docker compose | v5.1.4 | present |
| node | v24.15.0 | present (`/usr/local/bin`); pin is `.nvmrc` |
| npm | 11.12.1 | present |
| uv | 0.12.2 | present (Homebrew) |
| gh | 2.96.0 | present, authenticated |
| jq | 1.7.1-apple | present |
| shellcheck | 0.12.0 | installed in Phase 1 (Homebrew) |
| age | 1.4.0 | installed in Phase 1 (Homebrew) |
| sops | 3.13.3 | installed in Phase 1 (Homebrew) |
| python3 (system) | 3.9.6 | present |
| python3.12 | 3.12.13 | present; pin is `.python-version` |

## Pins resolved in Phase 1 (R-003, R-070)

- `.python-version` = 3.12.16: newest 3.12 release on python.org (2026-10-25);
  a python-build-standalone build of 3.12.16 exists.
- `.nvmrc` = 26.15.0: Node 26 "Lithium" is Active LTS (since 2026-10-28).
  26.15.0 (2026-12-07) is a security release; 26.15.1 (2026-12-17) is newer
  than 14 days and not a security release, so it is not chosen.
- `actions/checkout` v7.0.1 = `3d3c42e5aac5ba805825da76410c181273ba90b1`
  (git ls-remote; released 2026-07-20).
- Container images: see `infra/IMAGES.lock` (actionlint 1.7.12, gitleaks v8.30.1,
  shellcheck v0.12.0; each released at least 14 days before resolution).

`scripts/verify_tools.sh` on the development machine reports PIN MISMATCH for
node (v24.15.0) and python3.12 (3.12.13); see `docs/KNOWN_GAPS.md` KG-001.
