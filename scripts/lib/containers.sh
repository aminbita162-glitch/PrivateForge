#!/usr/bin/env bash
# Runs a command in a digest-pinned toolchain container with the repository
# mounted at /work, as the calling user, with UTC and C.UTF-8 (R-052d/f).
# Usage (sourced): pf_container <image-name> <none|bridge> <workdir-in-repo> <cmd...>
# shellcheck shell=bash

pf_container() {
  local name="$1" network="$2" workdir="$3"
  shift 3
  local root image
  root="$(git rev-parse --show-toplevel)"
  image="$(pf_image "$name")"
  case "$network" in
    none | bridge) ;;
    *)
      echo "pf_container: network must be none or bridge" >&2
      return 2
      ;;
  esac
  docker run --rm --network "$network" --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e LC_ALL=C.UTF-8 -e TZ=UTC \
    -e PYTHONDONTWRITEBYTECODE=1 -e PIP_DISABLE_PIP_VERSION_CHECK=1 -e PIP_NO_INPUT=1 \
    -e UV_CACHE_DIR=/tmp/uv-cache -e UV_LINK_MODE=copy -e UV_NO_PROGRESS=1 \
    -e UV_PYTHON_DOWNLOADS=never \
    -e npm_config_cache=/tmp/npm-cache -e npm_config_update_notifier=false \
    -e npm_config_fund=false \
    -v "$root:/work" -w "/work/$workdir" "$image" "$@"
}
