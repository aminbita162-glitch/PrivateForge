#!/usr/bin/env bash
# Workflow parity (R-050, GX3): every run step of every CI job except the
# aggregator "all-green" must be a single-line command tagged "# parity:<id>",
# and scripts/ci_local.sh must contain exactly the same (id, command) pairs as
# "run_step <id> <command>" lines.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

workflow=".github/workflows/ci.yml"
local_script="scripts/ci_local.sh"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-parity.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

awk -v err="$tmp/ci.err" '
  /^jobs:[[:space:]]*$/ { injobs = 1; next }
  injobs && /^  [A-Za-z0-9_-]+:[[:space:]]*$/ { job = $1; sub(/:$/, "", job); next }
  injobs && /^[[:space:]]*(- )?run:/ {
    if (job == "all-green") next
    line = $0
    if (match(line, /#[[:space:]]*parity:[a-z0-9-]+[[:space:]]*$/) == 0) {
      print "run step without single-line parity marker in job " job ": " line > err
      next
    }
    marker = substr(line, RSTART)
    cmd = substr(line, 1, RSTART - 1)
    sub(/^#[[:space:]]*parity:/, "", marker); sub(/[[:space:]]+$/, "", marker)
    sub(/^[[:space:]]*(- )?run:[[:space:]]*/, "", cmd); sub(/[[:space:]]+$/, "", cmd)
    if (cmd == "" || cmd ~ /^[|>]/) {
      print "parity step must be a single-line command: " line > err
      next
    }
    print marker "\t" cmd
  }
' "$workflow" | LC_ALL=C sort >"$tmp/ci.txt"

awk '
  /^run_step[[:space:]]/ {
    id = $2
    cmd = $0
    sub(/^run_step[[:space:]]+[^[:space:]]+[[:space:]]+/, "", cmd); sub(/[[:space:]]+$/, "", cmd)
    print id "\t" cmd
  }
' "$local_script" | LC_ALL=C sort >"$tmp/local.txt"

fail=0
if [[ -s "$tmp/ci.err" ]]; then
  cat "$tmp/ci.err" >&2
  fail=1
fi
if [[ ! -s "$tmp/ci.txt" ]]; then
  echo "FAIL: no parity steps found in $workflow" >&2
  fail=1
fi
dups="$(cut -f1 "$tmp/ci.txt" | uniq -d)"
if [[ -n "$dups" ]]; then
  echo "FAIL: duplicate parity ids in $workflow: $dups" >&2
  fail=1
fi
simple_re='^[a-z0-9-]+'$'\t''[A-Za-z0-9_./ =-]+$'
if LC_ALL=C grep -Evq "$simple_re" "$tmp/ci.txt" "$tmp/local.txt"; then
  echo "FAIL: parity commands must be simple commands (letters, digits, _ . / = - and spaces)" >&2
  fail=1
fi
if ! diff -u "$tmp/ci.txt" "$tmp/local.txt" >"$tmp/diff.txt"; then
  echo "FAIL: CI workflow and $local_script differ (--- ci.yml, +++ ci_local.sh):" >&2
  cat "$tmp/diff.txt" >&2
  fail=1
fi

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "PASS: workflow parity ($(wc -l <"$tmp/ci.txt" | tr -d ' ') steps)"
