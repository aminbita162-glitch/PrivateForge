#!/usr/bin/env bash
# Fetches pinned spaCy models of infra/models.lock into .cache/models/<name> (Phase 9 D1, R-073).
# The wheel must match its SHA-256; a model that was unpacked from the same hash is reused.
# Usage: scripts/fetch_models.sh [name ...]   (default: en_core_web_md)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

if [[ $# -eq 0 ]]; then
  set -- en_core_web_md
fi
tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-models.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

for name in "$@"; do
  url=""
  read -r url want < <(awk -v n="$name" '$1 == n && $4 == "-" { print $2, $3 }' infra/models.lock) || true
  if [[ -z "$url" ]]; then
    echo "FAIL: $name is not a model of infra/models.lock" >&2
    exit 1
  fi
  target=".cache/models/$name"
  if [[ -f "$target/.sha256" && "$(cat "$target/.sha256")" == "$want" ]]; then
    echo "PASS: $name is cached"
    continue
  fi
  curl -sS --fail --location --proto '=https' --retry 3 --max-time 900 -o "$tmp/$name.whl" "$url"
  have="$(openssl dgst -sha256 -r "$tmp/$name.whl" | cut -d' ' -f1)"
  if [[ "$have" != "$want" ]]; then
    echo "FAIL: $name: SHA-256 differs from infra/models.lock" >&2
    exit 1
  fi
  mkdir -p "$tmp/$name" .cache/models
  unzip -q "$tmp/$name.whl" -d "$tmp/$name"
  config="$(find "$tmp/$name" -name config.cfg | head -n 1)"
  if [[ -z "$config" ]]; then
    echo "FAIL: $name: no config.cfg in the wheel" >&2
    exit 1
  fi
  printf '%s\n' "$want" >"$(dirname "$config")/.sha256"
  rm -rf "$target"
  mv "$(dirname "$config")" "$target"
  echo "PASS: $name written to $target"
done
