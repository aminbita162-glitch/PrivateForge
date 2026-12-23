#!/usr/bin/env bash
# Fetches the pinned fonts of infra/models.lock into .cache/fonts/ (Phase 12 D5,
# R-073): DejaVu Sans Mono (Latin) and Vazirmatn Regular (Persian) render the
# synthetic OCR corpora. Sources and hashes are pinned; the files are never
# committed. Usage: scripts/fetch_fonts.sh
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-fonts.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
out=".cache/fonts"
mkdir -p "$out"

fetch() {
  local name="$1" url="$2" want="$3" file="$4"
  if [[ -f "$out/$file" ]]; then
    echo "PASS: $name is cached"
    return
  fi
  curl -sS --fail --location --proto '=https' --retry 3 --max-time 300 -o "$tmp/$file" "$url"
  local have
  have="$(openssl dgst -sha256 -r "$tmp/$file" | cut -d' ' -f1)"
  if [[ "$have" != "$want" ]]; then
    echo "FAIL: $name: SHA-256 differs from infra/models.lock" >&2
    exit 1
  fi
}

# dejavu_mono: one TTF inside the release tarball; the tarball hash is the gate.
read -r _ url want _ derived_want < <(
  awk '$1 == "dejavu_mono" { print $1, $2, $3, $4, $5 }' infra/models.lock
)
fetch dejavu_tarball "$url" "$want" dejavu.tar.bz2
tar -xjf "$tmp/dejavu.tar.bz2" -C "$tmp" dejavu-fonts-ttf-2.37/ttf/DejaVuSansMono.ttf
have="$(openssl dgst -sha256 -r "$tmp/dejavu-fonts-ttf-2.37/ttf/DejaVuSansMono.ttf" | cut -d' ' -f1)"
if [[ "$have" != "$derived_want" ]]; then
  echo "FAIL: DejaVuSansMono.ttf: SHA-256 differs from infra/models.lock" >&2
  exit 1
fi
mv "$tmp/dejavu-fonts-ttf-2.37/ttf/DejaVuSansMono.ttf" "$out/DejaVuSansMono.ttf"
echo "PASS: dejavu_mono written to $out"

read -r name url want _ _ < <(awk '$1 == "vazirmatn_regular" { print }' infra/models.lock)
fetch "$name" "$url" "$want" Vazirmatn-Regular.ttf
mv "$tmp/Vazirmatn-Regular.ttf" "$out/Vazirmatn-Regular.ttf"
echo "PASS: vazirmatn_regular written to $out"
