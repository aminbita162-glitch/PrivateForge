#!/usr/bin/env bash
# Pulls the named models into /models (maintenance profile only, scripts/fetch_models.sh).
# The server in this container uses the egress gateway; the server of the FULL profile never does.
set -euo pipefail
HTTPS_PROXY="http://$(cat /run/secrets/egress_proxy_auth)@egress-gateway:3128"
export HTTPS_PROXY
export NO_PROXY=127.0.0.1,localhost
ollama serve >/tmp/serve.log 2>&1 &
for _ in $(seq 60); do
  if ollama list >/dev/null 2>&1; then break; fi
  sleep 1
done
for name in "$@"; do
  ollama pull "$name"
done
ollama list
