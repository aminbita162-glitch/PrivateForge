#!/usr/bin/env bash
# Every gate of PART E in one report (Phase 17 D6): release/check_all.json, or PF_CHECK_ALL_OUT.
# Usage: scripts/check_all.sh [--collect]
#   without an option: runs the whole pipeline in a fresh clone (scripts/ci_local.sh, more than an
#     hour) and then reports
#   --collect: reports the results that exist: PF_CI_RESULTS (a file of ci_local.sh, which calls
#     this as its last step) or PF_CI_NEEDS (the results of the jobs, in the workflow)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"
# shellcheck source=scripts/lib/containers.sh
source "$root/scripts/lib/containers.sh"

results="$root/.cache/ci/check-all-results"
out="${PF_CHECK_ALL_OUT:-release/check_all.json}"
mkdir -p "$(dirname "$results")" "$(dirname "$out")"
case "${1:-}" in
  "")
    if [[ -n "$(git status --porcelain)" ]]; then
      echo "check_all: commit first; the report names a commit" >&2
      exit 1
    fi
    rc=0
    PF_CI_RESULTS="$results" scripts/ci_local.sh || rc=$?
    # The last step of ci_local.sh has written a report into its clone; this is the one to keep.
    [[ -s "$results" ]] || exit "$rc"
    ;;
  --collect)
    if [[ -n "${PF_CI_NEEDS:-}" ]]; then
      printf '%s\n' "$PF_CI_NEEDS" >"$results"
    elif [[ -n "${PF_CI_RESULTS:-}" ]]; then
      cp "$PF_CI_RESULTS" "$results"
    else
      echo "check_all: neither PF_CI_RESULTS nor PF_CI_NEEDS is set" >&2
      exit 2
    fi
    ;;
  *)
    echo "usage: $0 [--collect]" >&2
    exit 2
    ;;
esac
pf_container python none . python scripts/check_all.py --commit "$(git rev-parse HEAD)" \
  --results .cache/ci/check-all-results --images release/images.json --out "$out"
