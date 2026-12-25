#!/usr/bin/env bash
# Fetches pinned spaCy models of infra/models.lock into .cache/models/<name> (Phase 9 D1, R-073).
# The wheel must match its SHA-256; a model that was unpacked from the same hash is reused.
# Usage: scripts/fetch_models.sh [name ...]   (default: en_core_web_md)
#        scripts/fetch_models.sh --embedding [NAME]   (default: bge-m3-int8, about 570 MB)
#            writes to .cache/models/embedding/NAME, which the worker mounts read-only; an
#            interrupted download goes on where it stopped. The worker image (scripts/up.sh
#            builds it) then moves the weights into a file of their own, without a network.
#        scripts/fetch_models.sh --voice [NAME]   (default: PF_STT_MODEL, else large-v3-turbo)
#            the voices and one speech recognition model (small: 610 MB together,
#            large-v3-turbo: 1.7 GB) for .cache/models/voice, which the voice services mount
#        scripts/fetch_models.sh --local-model NAME [NAME ...]
# The last form is the only way local chat models get into the FULL profile (Phase 11 D1,
# RB-07 section 4): the backend is stopped, the egress gateway and its resolver run with a
# temporary allowlist that holds only the model registry, the models are pulled into the volume
# of the model server, and the normal allowlist is restored whatever happens. The owner names
# the models. Offline alternative: RB-07 section 4.2.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

# Hosts of the model registry: the manifests and the storage its downloads redirect to.
registry_hosts=(registry.ollama.ai dd20bb891979d25aebc8bec07b2b3bbc.r2.cloudflarestorage.com)
allowlist='acl allowed_dst dstdomain api.openai.com'
zone='  local-zone: "api.openai.com." transparent'

maintenance() {
  docker compose -f docker-compose.yml -f docker-compose.maintenance.yml \
    --profile full --profile maintenance "$@"
}

restore_allowlist() {
  local rc=$?
  maintenance rm --stop --force model-fetch >/dev/null 2>&1 || true
  if ! docker compose --profile full up --detach --wait --force-recreate unbound egress-gateway \
    || ! docker compose --profile full exec -T egress-gateway grep -Fqx "$allowlist" /etc/squid/squid.conf; then
    docker compose --profile full stop egress-gateway || true
    echo "FAIL: the normal allowlist is not restored; the egress gateway is stopped" >&2
    exit 1
  fi
  echo "PASS: the normal allowlist is active again"
  if [[ "$backend_was_running" == yes ]]; then
    docker compose --profile full up --detach --wait backend || rc=1
  fi
  rm -rf .cache/maintenance
  exit "$rc"
}

fetch_local_models() {
  local name host acl="acl allowed_dst dstdomain" zones=""
  # shellcheck source=scripts/lib/stack.sh
  source "$root/scripts/lib/stack.sh"
  if [[ $# -eq 0 ]]; then
    echo "usage: $0 --local-model NAME [NAME ...]" >&2
    exit 2
  fi
  for name in "$@"; do
    if [[ ! "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*(:[A-Za-z0-9._-]+)?$ ]]; then
      echo "FAIL: not a model name: $name" >&2
      exit 2
    fi
  done
  if foreign_stack; then
    echo "FAIL: the 'pf' stack belongs to another checkout; not touching it" >&2
    exit 1
  fi
  for host in "${registry_hosts[@]}"; do
    acl="$acl $host"
    zones="$zones  local-zone: \"$host.\" transparent"$'\n'
  done
  # Derived from the real files, so that nothing but the allowlist differs.
  grep -Fqx "$allowlist" infra/egress/squid.conf
  grep -Fqx "$zone" infra/unbound/unbound.conf
  mkdir -p .cache/maintenance
  awk -v old="$allowlist" -v new="$acl" '$0 == old { print new; next } { print }' \
    infra/egress/squid.conf >.cache/maintenance/squid.conf
  ZONES="$zones" awk -v old="$zone" '$0 == old { printf "%s", ENVIRON["ZONES"]; next } { print }' \
    infra/unbound/unbound.conf >.cache/maintenance/unbound.conf
  chmod 0755 .cache/maintenance
  chmod 0644 .cache/maintenance/squid.conf .cache/maintenance/unbound.conf

  backend_was_running=no
  if [[ -n "$(docker compose --profile full ps -q backend)" ]]; then backend_was_running=yes; fi
  trap restore_allowlist EXIT
  docker compose --profile full stop backend
  maintenance build model-fetch
  maintenance up --detach --wait --force-recreate unbound egress-gateway
  echo "temporary allowlist: ${registry_hosts[*]}"
  maintenance run --rm --no-deps model-fetch "$@"
}

# The runtime maps weights of a separate file instead of copying them (ADR-030): the model would
# not fit into the memory of the worker otherwise. Only a verified file gets here.
split_weights() {
  local source="$1" dir="$2"
  if ! docker image inspect pf-worker:local >/dev/null 2>&1; then
    echo "FAIL: image pf-worker:local not found (scripts/up.sh builds it); run this again then" >&2
    exit 1
  fi
  rm -rf "$dir/split"
  mkdir -p "$dir/split"
  # The image carries the compose project label; without it this is no part of the stack.
  docker run --rm --network none --label com.docker.compose.project= --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$root/$dir:/model" --entrypoint python \
    pf-worker:local -m app.workers.splitmodel "/model/$(basename "$source")" /model/split
  chmod 0644 "$dir/split/model.onnx" "$dir/split/model.data"
  mv "$dir/split/model.data" "$dir/split/model.onnx" "$dir/"
  rmdir "$dir/split"
  rm -f "$source"
}

fetch_embedding() {
  local name="$1" file url want target dir found=no
  while read -r file url want _; do
    found=yes
    target=".cache/models/embedding/$file"
    dir="$(dirname "$target")"
    if [[ -f "$target" && -f "$target.sha256" && "$(cat "$target.sha256")" == "$want" ]]; then
      echo "PASS: $file is cached"
      continue
    fi
    mkdir -p "$dir"
    # A complete part is left when the split could not run; asking for more of it is an error.
    if [[ ! -f "$target.part" ]] \
      || [[ "$(openssl dgst -sha256 -r "$target.part" | cut -d' ' -f1)" != "$want" ]]; then
      curl -sS --fail --location --proto '=https' --retry 5 --retry-all-errors --continue-at - \
        -o "$target.part" "$url"
    fi
    if [[ "$(openssl dgst -sha256 -r "$target.part" | cut -d' ' -f1)" != "$want" ]]; then
      rm -f "$target.part"
      echo "FAIL: $file: SHA-256 differs from infra/models.lock" >&2
      exit 1
    fi
    chmod 0644 "$target.part"
    # Only a verified file gets the name that the worker looks for.
    if [[ "$file" == */model.onnx ]]; then
      split_weights "$target.part" "$dir"
    else
      mv "$target.part" "$target"
    fi
    printf '%s\n' "$want" >"$target.sha256"
    echo "PASS: $file written to $target"
  done < <(awk -v p="$name/" 'index($1, p) == 1 && $4 == "-"' infra/models.lock)
  if [[ "$found" == no ]]; then
    echo "FAIL: $name is not an embedding model of infra/models.lock" >&2
    exit 1
  fi
}

if [[ "${1:-}" == --embedding ]]; then
  fetch_embedding "${2:-bge-m3-int8}"
  exit 0
fi

# Every file of infra/models.lock whose name starts with the given prefix, as it is.
fetch_plain() {
  local prefix="$1" file url want target found=no
  while read -r file url want _; do
    found=yes
    target=".cache/models/$file"
    if [[ -f "$target" && -f "$target.sha256" && "$(cat "$target.sha256")" == "$want" ]]; then
      echo "PASS: $file is cached"
      continue
    fi
    mkdir -p "$(dirname "$target")"
    if [[ ! -f "$target.part" ]] \
      || [[ "$(openssl dgst -sha256 -r "$target.part" | cut -d' ' -f1)" != "$want" ]]; then
      curl -sS --fail --location --proto '=https' --retry 5 --retry-all-errors --continue-at - \
        -o "$target.part" "$url"
    fi
    if [[ "$(openssl dgst -sha256 -r "$target.part" | cut -d' ' -f1)" != "$want" ]]; then
      rm -f "$target.part"
      echo "FAIL: $file: SHA-256 differs from infra/models.lock" >&2
      exit 1
    fi
    chmod 0644 "$target.part"
    mv "$target.part" "$target"
    printf '%s\n' "$want" >"$target.sha256"
    echo "PASS: $file written to $target"
  done < <(awk -v p="$prefix/" 'index($1, p) == 1 && $4 == "-"' infra/models.lock)
  if [[ "$found" == no ]]; then
    echo "FAIL: $prefix is not in infra/models.lock" >&2
    exit 1
  fi
}

if [[ "${1:-}" == --voice ]]; then
  fetch_plain "voice/stt/${2:-${PF_STT_MODEL:-large-v3-turbo}}"
  fetch_plain voice/tts
  exit 0
fi

if [[ "${1:-}" == --local-model ]]; then
  shift
  fetch_local_models "$@"
  exit 0
fi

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
  curl -sS --fail --location --proto '=https' --retry 8 --max-time 900 -o "$tmp/$name.whl" "$url"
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
