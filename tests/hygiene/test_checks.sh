#!/usr/bin/env bash
# Self-tests for the Phase 1 hygiene checks (R-067): each check must PASS on a
# clean repository and FAIL on a planted violation. Runs in throwaway git
# repositories under a temp dir; needs only git and bash (no network, no docker).
set -euo pipefail
src="$(git rev-parse --show-toplevel)"

# Isolate from any user/system git configuration.
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=fixture GIT_AUTHOR_EMAIL=fixture@example.invalid
export GIT_COMMITTER_NAME=fixture GIT_COMMITTER_EMAIL=fixture@example.invalid
export GIT_AUTHOR_DATE=2000-01-01T00:00:00Z GIT_COMMITTER_DATE=2000-01-01T00:00:00Z

tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-selftest.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

passed=0
failed=0

# The forbidden word is assembled at runtime so this file never contains it.
trace_word="$(printf 'c%saude' l)"
trace_upper="$(printf '%s' "$trace_word" | tr '[:lower:]' '[:upper:]')"
trailer="$(printf 'Co-Author%sd-By' e)"

new_repo() {
  local dir
  dir="$(mktemp -d "$tmp/repo.XXXXXX")"
  mkdir -p "$dir/scripts/lib" "$dir/.github/workflows" "$dir/infra"
  cp "$src"/scripts/check_*.sh "$dir/scripts/"
  cp "$src/scripts/lib/images.sh" "$src/scripts/lib/waivers.sh" "$dir/scripts/lib/"
  git -C "$dir" init -q -b main
  git -C "$dir" config core.autocrlf false
  printf '%s\n' "$dir"
}

commit_all() {
  git -C "$1" add -A
  git -C "$1" commit -q -m "${2:-test: fixture}"
}

expect() {
  local want="$1" name="$2" dir="$3"
  shift 3
  local rc=0
  (cd "$dir" && "$@") >"$tmp/out.txt" 2>&1 || rc=$?
  if { [[ "$want" == pass ]] && [[ $rc -eq 0 ]]; } ||
    { [[ "$want" == fail ]] && [[ $rc -ne 0 ]]; }; then
    echo "ok   - $name"
    passed=$((passed + 1))
  else
    echo "FAIL - $name (expected $want, rc=$rc)"
    sed 's/^/       /' "$tmp/out.txt"
    failed=$((failed + 1))
  fi
}

write_parity_fixture() {
  local dir="$1" local_cmd="$2"
  cat >"$dir/.github/workflows/ci.yml" <<'EOF'
name: CI
on: push
jobs:
  hygiene:
    runs-on: ubuntu-latest
    steps:
      - name: one
        run: scripts/check_modes.sh # parity:modes
      - name: two
        run: scripts/run_gitleaks.sh --history # parity:gitleaks
  all-green:
    runs-on: ubuntu-latest
    steps:
      - run: |
          echo aggregator
EOF
  cat >"$dir/scripts/ci_local.sh" <<EOF
#!/usr/bin/env bash
run_step modes scripts/check_modes.sh
run_step gitleaks $local_cmd
EOF
  chmod +x "$dir/scripts/ci_local.sh"
}

# --- check_traces.sh --------------------------------------------------------
d="$(new_repo)"; echo "hello" >"$d/a.txt"; commit_all "$d"
expect pass "traces: clean repo (scanner does not match itself)" "$d" scripts/check_traces.sh

d="$(new_repo)"; echo "made by $trace_upper" >"$d/a.txt"; commit_all "$d"
expect fail "traces: pattern in tracked file (case-insensitive)" "$d" scripts/check_traces.sh

d="$(new_repo)"; echo "x" >"$d/a.txt"; commit_all "$d" "docs: note from $trace_word"
expect fail "traces: pattern in commit message" "$d" scripts/check_traces.sh

d="$(new_repo)"; echo "x" >"$d/a.txt"
commit_all "$d" "$(printf 'feat: x\n\n%s: someone <s@example.invalid>' "$trailer")"
expect fail "traces: co-author trailer in history" "$d" scripts/check_traces.sh

d="$(new_repo)"; echo "x" >"$d/a.txt"; commit_all "$d"
git -C "$d" branch "feature/$trace_word"
expect fail "traces: pattern in branch name" "$d" scripts/check_traces.sh

d="$(new_repo)"; echo "x" >"$d/a.txt"; commit_all "$d"
git -C "$d" tag -a v1 -m "release by $trace_word"
expect fail "traces: pattern in annotated tag message" "$d" scripts/check_traces.sh

d="$(new_repo)"; echo "x" >"$d/a.txt"; commit_all "$d"
echo "$trace_word" >"$d/b.txt"; git -C "$d" add b.txt
expect fail "traces: pattern in staged file (--staged)" "$d" scripts/check_traces.sh --staged
git -C "$d" rm -q --cached b.txt; rm "$d/b.txt"
expect pass "traces: --staged with nothing staged" "$d" scripts/check_traces.sh --staged

# --- check_case_collisions.sh ----------------------------------------------
d="$(new_repo)"; echo "x" >"$d/a.txt"; commit_all "$d"
expect pass "case: no collisions" "$d" scripts/check_case_collisions.sh
blob="$(echo y | git -C "$d" hash-object -w --stdin)"
git -C "$d" update-index --add --cacheinfo "100644,$blob,A.txt"
expect fail "case: file collision A.txt/a.txt" "$d" scripts/check_case_collisions.sh

d="$(new_repo)"; echo "x" >"$d/a.txt"; commit_all "$d"
blob="$(echo y | git -C "$d" hash-object -w --stdin)"
git -C "$d" update-index --add --cacheinfo "100644,$blob,Docs/one.md"
git -C "$d" update-index --add --cacheinfo "100644,$blob,docs/two.md"
expect fail "case: directory collision Docs/docs" "$d" scripts/check_case_collisions.sh

# --- check_modes.sh ---------------------------------------------------------
d="$(new_repo)"; printf '#!/bin/sh\necho ok\n' >"$d/ok.sh"; chmod +x "$d/ok.sh"; commit_all "$d"
expect pass "modes: executable LF script" "$d" scripts/check_modes.sh

d="$(new_repo)"; printf '#!/bin/sh\necho ok\n' >"$d/bad.sh"; chmod -x "$d/bad.sh"; commit_all "$d"
git -C "$d" update-index --chmod=-x bad.sh
expect fail "modes: script without +x" "$d" scripts/check_modes.sh

d="$(new_repo)"; printf '#!/bin/sh\r\necho ok\r\n' >"$d/crlf.sh"; chmod +x "$d/crlf.sh"; commit_all "$d"
expect fail "modes: script with CRLF" "$d" scripts/check_modes.sh

d="$(new_repo)"; mkdir -p "$d/scripts/git-hooks"; printf '#!/bin/sh\n' >"$d/scripts/git-hooks/pre-commit"
chmod -x "$d/scripts/git-hooks/pre-commit"; commit_all "$d"
git -C "$d" update-index --chmod=-x scripts/git-hooks/pre-commit
expect fail "modes: git hook without +x" "$d" scripts/check_modes.sh

# --- check_line_endings.sh --------------------------------------------------
d="$(new_repo)"; printf 'a\nb\n' >"$d/lf.txt"; commit_all "$d"
expect pass "eol: LF only" "$d" scripts/check_line_endings.sh
printf 'a\r\nb\r\n' >"$d/crlf.txt"; commit_all "$d"
expect fail "eol: CRLF text file" "$d" scripts/check_line_endings.sh

d="$(new_repo)"; printf 'a\r\nb\n' >"$d/mixed.txt"; commit_all "$d"
expect fail "eol: mixed line endings" "$d" scripts/check_line_endings.sh

# --- check_workflow_parity.sh -----------------------------------------------
d="$(new_repo)"; write_parity_fixture "$d" "scripts/run_gitleaks.sh --history"
expect pass "parity: identical id/command pairs" "$d" scripts/check_workflow_parity.sh

d="$(new_repo)"; write_parity_fixture "$d" "scripts/run_gitleaks.sh --staged"
expect fail "parity: same id, different command" "$d" scripts/check_workflow_parity.sh

d="$(new_repo)"; write_parity_fixture "$d" "scripts/run_gitleaks.sh --history"
sed -i.bak '/run_step gitleaks/d' "$d/scripts/ci_local.sh"
expect fail "parity: step missing locally" "$d" scripts/check_workflow_parity.sh

d="$(new_repo)"; write_parity_fixture "$d" "scripts/run_gitleaks.sh --history"
sed -i.bak 's/ # parity:gitleaks//' "$d/.github/workflows/ci.yml"
expect fail "parity: CI run step without marker" "$d" scripts/check_workflow_parity.sh

d="$(new_repo)"; write_parity_fixture "$d" "scripts/run_gitleaks.sh --history"
sed -i.bak 's#run: scripts/check_modes.sh \# parity:modes#run: | \# parity:modes#' "$d/.github/workflows/ci.yml"
expect fail "parity: multi-line CI run step" "$d" scripts/check_workflow_parity.sh

# --- check_toolchain_pins.sh -----------------------------------------------
write_pins_fixture() {
  local dir="$1" node_engine="$2"
  printf '3.12.16\n' >"$dir/.python-version"
  printf '26.15.0\n' >"$dir/.nvmrc"
  digest="sha256:$(printf '%064d' 0)"
  printf 'python python:3.12.16-slim %s 2000-01-01 x\nnode node:26.15.0-slim %s 2000-01-01 x\n' \
    "$digest" "$digest" >"$dir/infra/IMAGES.lock"
  mkdir -p "$dir/frontend" "$dir/backend"
  printf '{\n  "engines": {\n    "node": "%s"\n  }\n}\n' "$node_engine" >"$dir/frontend/package.json"
  printf 'requires-python = "==3.12.*"\n' >"$dir/backend/pyproject.toml"
}
d="$(new_repo)"; write_pins_fixture "$d" "26.15.0"; commit_all "$d"
expect pass "pins: consistent toolchain pins" "$d" scripts/check_toolchain_pins.sh
d="$(new_repo)"; write_pins_fixture "$d" "26.14.0"; commit_all "$d"
expect fail "pins: engines.node differs from .nvmrc" "$d" scripts/check_toolchain_pins.sh
d="$(new_repo)"; write_pins_fixture "$d" "26.15.0"; printf '3.12.15\n' >"$d/.python-version"; commit_all "$d"
expect fail "pins: python image differs from .python-version" "$d" scripts/check_toolchain_pins.sh

# --- scripts/lib/images.sh --------------------------------------------------
d="$(new_repo)"
digest="sha256:$(printf '%064d' 0)"
cat >"$d/infra/IMAGES.lock" <<EOF
# name image:tag digest date purpose
good   example/tool:1.0   $digest   2000-01-01  fixture
nodig  example/tool:1.0   latest    2000-01-01  fixture
dup    example/a:1        $digest   2000-01-01  fixture
dup    example/b:1        $digest   2000-01-01  fixture
EOF
commit_all "$d"
expect pass "images: pinned entry resolves" "$d" bash -c 'source scripts/lib/images.sh && [[ "$(pf_image good)" == "example/tool:1.0@'"$digest"'" ]]'
expect fail "images: unpinned entry rejected" "$d" bash -c 'source scripts/lib/images.sh && pf_image nodig'
expect fail "images: duplicate entry rejected" "$d" bash -c 'source scripts/lib/images.sh && pf_image dup'
expect fail "images: unknown entry rejected" "$d" bash -c 'source scripts/lib/images.sh && pf_image missing'

# --- scripts/lib/waivers.sh -------------------------------------------------
waiver_repo() {
  local dir
  dir="$(new_repo)"
  mkdir -p "$dir/docs"
  printf '| ID | Advisory | Package@version | Scanner | Reason | Expires | Approved by |\n' >"$dir/docs/WAIVERS.md"
  printf '| --- | --- | --- | --- | --- | --- | --- |\n' >>"$dir/docs/WAIVERS.md"
  if [[ $# -gt 0 ]]; then printf '%s\n' "$@" >>"$dir/docs/WAIVERS.md"; fi
  printf '%s\n' "$dir"
}
row_ok="| W-1 | GHSA-aaaa-bbbb-cccc | a@1 | pip-audit | why | 2099-12-31 | owner |"
row_other="| W-2 | CVE-2000-1 | b@1 | npm audit | why | 2099-12-31 | owner |"
expect pass "waivers: empty table waives nothing" "$(waiver_repo)" \
  bash -c 'source scripts/lib/waivers.sh && out="$(pf_waivers pip-audit)" && [[ "$out" == "$1" ]]' _ ""
expect pass "waivers: only rows of the scanner" "$(waiver_repo "$row_ok" "$row_other")" \
  bash -c 'source scripts/lib/waivers.sh && out="$(pf_waivers pip-audit)" && [[ "$out" == "$1" ]]' _ "GHSA-aaaa-bbbb-cccc"
today="$(date -u +%Y-%m-%d)"
expect pass "waivers: valid on the expiry date" "$(waiver_repo "${row_ok/2099-12-31/$today}")" \
  bash -c 'source scripts/lib/waivers.sh && out="$(pf_waivers pip-audit)" && [[ "$out" == "$1" ]]' _ "GHSA-aaaa-bbbb-cccc"
expect fail "waivers: expired row" "$(waiver_repo "${row_ok/2099-12-31/2020-01-01}")" \
  bash -c 'source scripts/lib/waivers.sh && pf_waivers pip-audit'
expect fail "waivers: row without expiry date" "$(waiver_repo "${row_ok/2099-12-31/}")" \
  bash -c 'source scripts/lib/waivers.sh && pf_waivers pip-audit'
expect fail "waivers: row without approval" "$(waiver_repo "${row_ok/owner/}")" \
  bash -c 'source scripts/lib/waivers.sh && pf_waivers pip-audit'

echo "selftest: $passed passed, $failed failed"
if [[ "$failed" -ne 0 ]]; then
  exit 1
fi
