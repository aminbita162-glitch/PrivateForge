#!/usr/bin/env bash
# Resolves a pinned container image reference from infra/IMAGES.lock (R-072).
# Usage (sourced): pf_image <name>  -> prints "<image>:<tag>@sha256:<digest>"
# shellcheck shell=bash

pf_image() {
  local name="$1" lock matches ref
  lock="$(git rev-parse --show-toplevel)/infra/IMAGES.lock"
  if [[ ! -f "$lock" ]]; then
    echo "IMAGES.lock not found: $lock" >&2
    return 1
  fi
  matches="$(awk -v n="$name" '$1 == n' "$lock" | wc -l | tr -d ' ')"
  if [[ "$matches" != "1" ]]; then
    echo "image '$name' must appear exactly once in IMAGES.lock (found $matches)" >&2
    return 1
  fi
  ref="$(awk -v n="$name" '$1 == n { print $2 "@" $3 }' "$lock")"
  if [[ ! "$ref" =~ ^[a-z0-9./_-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$ ]]; then
    echo "image '$name' is not pinned as name:tag@sha256:<64 hex> in IMAGES.lock" >&2
    return 1
  fi
  printf '%s\n' "$ref"
}
