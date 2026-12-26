#!/usr/bin/env bash
# Reproducibility report (Phase 17 D5, ADR-025): builds the images of the application twice in a row
# without any cache and lists what differs. Best effort: a difference is a line in the report and no
# error, because Debian packages come from an archive that changes (KG-007). Both builds need the
# network for their download stages. Writes .cache/ci/repro-report.md.
# Usage: scripts/repro_report.sh [IMAGE...]   (default: backend egress-gateway unbound)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/stack.sh
source "$root/scripts/lib/stack.sh"

[[ $# -gt 0 ]] || set -- backend egress-gateway unbound
report="$root/.cache/ci/repro-report.md"
work="$(mktemp -d "${TMPDIR:-/tmp}/pf-repro.XXXXXX")"
trap 'rm -rf "$work"' EXIT
mkdir -p "$(dirname "$report")"
epoch="$(git log -1 --format=%ct)"

context_of() { # context_of <image>: directory and target
  case "$1" in
    backend | worker) echo "backend $1" ;;
    egress-gateway) echo "infra/egress" ;;
    unbound) echo "infra/unbound" ;;
    *)
      echo "repro: unknown image $1" >&2
      return 2
      ;;
  esac
}
files_of() { # files_of <tag>: path, mode, size and checksum of every file
  docker run --rm --network none --read-only --user 0:0 --entrypoint /bin/sh "$1" -c \
    'find / -xdev \( -path /proc -o -path /sys -o -path /dev \) -prune -o -type f -exec sha256sum {} +' \
    2>/dev/null | sort -k2
}

{
  echo "# Reproducibility report"
  echo
  echo "Commit $(git rev-parse HEAD), $(uname -sm), engine $(docker version --format '{{.Server.Version}}')."
} >"$report"
for image in "$@"; do
  read -r directory target < <(context_of "$image")
  for run in 1 2; do
    build_images docker build --quiet --no-cache --provenance=false \
      --build-arg "SOURCE_DATE_EPOCH=$epoch" ${target:+--target "$target"} \
      --tag "pf-repro-$image:$run" "$directory" >/dev/null
    docker image inspect --format '{{.Id}}' "pf-repro-$image:$run" >"$work/$run.id"
    docker image inspect --format '{{range .RootFS.Layers}}{{println .}}{{end}}' "pf-repro-$image:$run" >"$work/$run.layers"
    files_of "pf-repro-$image:$run" >"$work/$run.files"
  done
  same="$(comm -12 <(sort "$work/1.layers") <(sort "$work/2.layers") | grep -c sha256 || true)"
  {
    echo
    echo "## $image"
    echo
    echo "- first build \`$(<"$work/1.id")\`, second build \`$(<"$work/2.id")\`:" \
      "$(cmp -s "$work/1.id" "$work/2.id" && echo identical || echo different)"
    echo "- layers that are identical: $same of $(grep -c sha256 "$work/1.layers")"
    echo "- files with another content: $(diff "$work/1.files" "$work/2.files" | grep -c '^>' || true)" \
      "of $(wc -l <"$work/1.files" | tr -d ' ')"
    diff "$work/1.files" "$work/2.files" | awk '/^>/ { print "  - `" $3 "`" }' | head -40 || true
  } >>"$report"
  docker image rm --force "pf-repro-$image:1" "pf-repro-$image:2" >/dev/null
done
cat "$report"
