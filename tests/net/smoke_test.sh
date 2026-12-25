#!/usr/bin/env bash
# Compose smoke test (gate G36): through the published port only, verified against
# the internal CA: the SPA is served with the exact C10 CSP and the C1.4 headers,
# the API is reverse-proxied to the backend health endpoint, SPA routes fall back
# to index.html, hashed assets are immutable, and the Server header is absent.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
bind_ip="${PF_VPN_BIND_IP:-127.0.0.1}"
ca="${PF_CA_FILE:-$root/run/certs/ca.pem}"
base="https://localhost"
resolve=(--resolve "localhost:443:$bind_ip")
csp="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; font-src 'self'; media-src 'self' blob:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; frame-src 'none'; require-trusted-types-for 'script'; trusted-types default; upgrade-insecure-requests"

tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-smoke.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
pass=0
fail=0
check() {
  if [[ "$1" == yes ]]; then
    printf 'PASS %s\n' "$2"
    pass=$((pass + 1))
  else
    printf 'FAIL %s\n' "$2"
    fail=$((fail + 1))
  fi
}
get() { # get <name> <path>: headers -> $tmp/<name>.h, body -> $tmp/<name>.b, prints status
  curl -sS --proto =https --cacert "$ca" "${resolve[@]}" --max-time 10 \
    -D "$tmp/$1.h" -o "$tmp/$1.b" -w '%{http_code}' "$base$2"
}
header() { # header <name> <header>: value without CR
  awk -v h="$(tr '[:upper:]' '[:lower:]' <<<"$2")" 'BEGIN { FS = ": " }
    tolower($1) == h { sub(/^[^:]*: /, ""); sub(/\r$/, ""); print; exit }' "$tmp/$1.h"
}

status="$(get index /)"
check "$( [[ "$status" == 200 ]] && echo yes || echo no)" "GET / => $status"
check "$(grep -q '<div id="root">' "$tmp/index.b" && echo yes || echo no)" "GET / serves the SPA index.html"
check "$( [[ "$(header index Content-Security-Policy)" == "$csp" ]] && echo yes || echo no)" "CSP equals C10"
for pair in \
  "Strict-Transport-Security=max-age=63072000; includeSubDomains" \
  "Referrer-Policy=no-referrer" \
  "X-Content-Type-Options=nosniff" \
  "Cross-Origin-Opener-Policy=same-origin" \
  "Cross-Origin-Resource-Policy=same-origin" \
  "Cross-Origin-Embedder-Policy=require-corp" \
  "Permissions-Policy=camera=(), microphone=(self), geolocation=()" \
  "Cache-Control=no-cache"; do
  name="${pair%%=*}"
  want="${pair#*=}"
  got="$(header index "$name")"
  check "$( [[ "$got" == "$want" ]] && echo yes || echo no)" "$name: $got"
done
check "$( [[ -z "$(header index Server)" ]] && echo yes || echo no)" "no Server header"

status="$(get health /api/v1/health)"
check "$( [[ "$status" == 200 && "$(cat "$tmp/health.b")" == '{"status":"ok","db":"ok","keys":"locked"}' ]] && echo yes || echo no)" \
  "GET /api/v1/health => $status $(cat "$tmp/health.b")"
check "$( [[ -n "$(header health X-Request-Id)" ]] && echo yes || echo no)" "API response carries X-Request-Id"

status="$(get spa /some/client/route)"
check "$( [[ "$status" == 200 ]] && cmp -s "$tmp/spa.b" "$tmp/index.b" && echo yes || echo no)" \
  "SPA route falls back to index.html => $status"

asset="$(grep -o '/assets/[A-Za-z0-9._-]*\.js' "$tmp/index.b" | head -n 1 || true)"
if [[ -n "$asset" ]]; then
  status="$(get asset "$asset")"
  check "$( [[ "$status" == 200 && "$(header asset Cache-Control)" == "public, max-age=31536000, immutable" ]] && echo yes || echo no)" \
    "hashed asset $asset => $status, Cache-Control $(header asset Cache-Control)"
else
  check no "index.html references a hashed /assets/*.js file"
fi

status="$(get metrics /metrics)"
check "$( [[ "$status" == 404 ]] && ! grep -q pf_ "$tmp/metrics.b" && echo yes || echo no)" "GET /metrics through the proxy => $status"
# The same path answers on the internal network, so the 404 above is the proxy's doing.
inside="$(docker compose --profile core exec -T backend python -c \
  "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/metrics', timeout=5).read().decode())" || true)"
check "$( [[ "$inside" == *"pf_keys_unlocked 0"* && "$inside" == *"pf_database_up 1"* ]] && echo yes || echo no)" \
  "the backend answers /metrics on the internal network"

plain="$(curl -sS "${resolve[@]}" --max-time 5 -o /dev/null -w '%{http_code}' "http://localhost:443/" 2>/dev/null || true)"
check "$( [[ "$plain" != 200 ]] && echo yes || echo no)" "plain HTTP on the published port is refused (status ${plain:-none})"

echo "smoke_test: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
