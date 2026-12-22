#!/usr/bin/env bash
# Owner-run contract test against the real OpenAI API (Phase 7 D6, V9 [M]). Not part of CI.
# Needs the running CORE stack (scripts/up.sh) and a real key in run/secrets/openai_api_key.
# The calls run inside the backend container through the egress proxy. Spend cap: 3 calls,
# at most 16 output tokens each, no retries. The key is never printed.
# Usage: scripts/contract_openai.sh --responses-model <id> --chat-model <id>
#        (use models without reasoning: 16 tokens leave no room for it)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"

if [[ $# -ne 4 || "$1" != --responses-model || "$3" != --chat-model ]]; then
  echo "usage: $0 --responses-model <id> --chat-model <id>" >&2
  exit 2
fi
if ! docker compose --profile core exec -T backend test -s /run/secrets/openai_api_key; then
  echo "FAIL: the backend is not running or run/secrets/openai_api_key is empty" >&2
  exit 1
fi
docker compose --profile core exec -T backend python - "$@" <tests/contract/openai_contract.py
