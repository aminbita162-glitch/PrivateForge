#!/usr/bin/env bash
# Action pin resolution (R-054): every `uses: owner/repo@<full-sha>` in the
# workflows must resolve to a ref that exists in the action repository.
# Regression guard: a one-character typo in a pinned sha once reached CI and
# failed at "Prepare all required actions" three times (Phase 8).
# Needs the network (git ls-remote); run by the deps-audit job.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

workflows=(.github/workflows/*.yml)
refs=$(grep -hoE 'uses: +[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}' "${workflows[@]}" \
  | sed -E 's/^uses: +//')
if [[ -z "$refs" ]]; then
  echo "FAIL: no pinned actions found" >&2
  exit 1
fi

fail=0
while read -r spec; do
  repo="${spec%@*}"
  sha="${spec##*@}"
  remote="https://github.com/${repo}.git"
  if grep -qx "$sha" < <(git ls-remote "$remote" </dev/null 2>/dev/null | cut -f1); then
    echo "PASS: ${repo}@${sha:0:12} resolves"
  else
    echo "FAIL: ${repo}@${sha} does not resolve (ls-remote of ${remote})" >&2
    fail=1
  fi
done < <(printf '%s\n' "$refs" | sort -u)

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "PASS: every pinned action sha resolves"