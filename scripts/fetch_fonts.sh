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

# cached NAME FILE SHA256: a cached file is used only when it still has the pinned hash.
cached() {
  [[ -f "$out/$2" && "$(openssl dgst -sha256 -r "$out/$2" | cut -d' ' -f1)" == "$3" ]] || return 1
  echo "PASS: $1 is cached"
}

fetch() {
  local name="$1" url="$2" want="$3" file="$4" have
  curl -sS --fail --location --proto '=https' --retry 8 --max-time 300 -o "$tmp/$file" "$url"
  have="$(openssl dgst -sha256 -r "$tmp/$file" | cut -d' ' -f1)"
  if [[ "$have" != "$want" ]]; then
    echo "FAIL: $name: SHA-256 differs from infra/models.lock" >&2
    exit 1
  fi
}

# dejavu_mono: one TTF inside the release tarball; both hashes are pinned.
read -r _ url want _ derived_want < <(awk '$1 == "dejavu_mono"' infra/models.lock)
if ! cached dejavu_mono DejaVuSansMono.ttf "$derived_want"; then
  fetch dejavu_tarball "$url" "$want" dejavu.tar.bz2
  ttf="dejavu-fonts-ttf-2.37/ttf/DejaVuSansMono.ttf"
  tar -xjf "$tmp/dejavu.tar.bz2" -C "$tmp" "$ttf"
  if [[ "$(openssl dgst -sha256 -r "$tmp/$ttf" | cut -d' ' -f1)" != "$derived_want" ]]; then
    echo "FAIL: DejaVuSansMono.ttf: SHA-256 differs from infra/models.lock" >&2
    exit 1
  fi
  mv "$tmp/$ttf" "$out/DejaVuSansMono.ttf"
  echo "PASS: dejavu_mono written to $out"
fi

read -r name url want _ < <(awk '$1 == "vazirmatn_regular"' infra/models.lock)
if ! cached "$name" Vazirmatn-Regular.ttf "$want"; then
  fetch "$name" "$url" "$want" Vazirmatn-Regular.ttf
  mv "$tmp/Vazirmatn-Regular.ttf" "$out/Vazirmatn-Regular.ttf"
  echo "PASS: $name written to $out"
fi
