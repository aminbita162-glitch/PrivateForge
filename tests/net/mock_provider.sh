#!/usr/bin/env bash
# Files of the provider mock in docker-compose.local-only.yml (sourced by the suites that use it):
# a throwaway certificate for api.openai.com and a synthetic key, both only for that stack.
# shellcheck shell=bash

mock_provider_files() { # mock_provider_files <state directory> <private work directory>
  local state="$1" work="$2"
  rm -rf "$state"
  mkdir -p "$state/ca" "$state/tls"
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 2 -subj "/CN=synthetic test CA" \
    -keyout "$work/ca.key" -out "$state/ca/ca.pem" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=api.openai.com" \
    -keyout "$state/tls/server.key" -out "$work/server.csr" 2>/dev/null
  printf 'subjectAltName = DNS:api.openai.com\nbasicConstraints = critical, CA:FALSE\n' >"$work/server.ext"
  openssl x509 -req -in "$work/server.csr" -CA "$state/ca/ca.pem" -CAkey "$work/ca.key" \
    -CAserial "$work/ca.srl" -CAcreateserial -days 2 -sha256 -extfile "$work/server.ext" -out "$state/tls/server.crt" 2>/dev/null
  printf 'synthetic-%s\n' "$(openssl rand -hex 12)" >"$state/openai_api_key"
  chmod 0755 "$state" "$state/ca" "$state/tls"
  chmod 0444 "$state/ca/ca.pem" "$state/tls/server.crt" "$state/tls/server.key" "$state/openai_api_key"
}
