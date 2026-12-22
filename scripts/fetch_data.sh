#!/usr/bin/env bash
# Fetches the pinned data files of infra/models.lock (Phase 6 D1, R-073) and writes
# the derived files that are vendored in the repository. Both the download and the
# derived file must match their SHA-256 in the lock; nothing is written otherwise.
# Derivation of common_passwords: printable ASCII entries of at least 14 characters
# (shorter ones can never pass the C4 length rule), without "@" (no mail addresses),
# lowercased, sorted, unique.
# Usage: scripts/fetch_data.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
export LC_ALL=C
name=common_passwords

sha256() {
  openssl dgst -sha256 -r "$1" | cut -d' ' -f1
}

read -r url source_sha target target_sha < <(
  awk -v n="$name" '$1 == n { print $2, $3, $4, $5 }' infra/models.lock
)
tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-data.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

curl -sS --fail --location --proto '=https' --max-time 120 -o "$tmp/source" "$url"
if [[ "$(sha256 "$tmp/source")" != "$source_sha" ]]; then
  echo "FAIL: $name: source SHA-256 differs from infra/models.lock" >&2
  exit 1
fi
awk 'length($0) >= 14 && !/[^ -~]/ && !/@/ { print tolower($0) }' "$tmp/source" |
  sort -u >"$tmp/derived"
actual="$(sha256 "$tmp/derived")"
if [[ "$actual" != "$target_sha" ]]; then
  echo "FAIL: $name: derived SHA-256 is $actual, infra/models.lock says $target_sha" >&2
  exit 1
fi
mkdir -p "$(dirname "$target")"
cp "$tmp/derived" "$target"
chmod 0644 "$target"
echo "PASS: $name: $(wc -l <"$target" | tr -d ' ') entries written to $target"
