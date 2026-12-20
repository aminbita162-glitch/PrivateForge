#!/usr/bin/env bash
# Local CA and server certificates (Phase 3 D2) with openssl (LibreSSL or OpenSSL).
#   run/certs/ca.pem                      internal CA certificate (public)
#   run/certs/ca/ca.key                   CA private key (owner only, never mounted)
#   run/certs/caddy/{fullchain.pem,key.pem}      SAN: localhost, 127.0.0.1, PF_DOMAIN
#   run/certs/postgres/{server.crt,server.key}   SAN: postgres
# Keys stay in run/certs (gitignored). Refuses to overwrite existing files.
# Usage: scripts/gen_certs.sh [--dir <dir>]   (PF_DOMAIN from the environment)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
# shellcheck source=scripts/lib/secret_files.sh
source "$root/scripts/lib/secret_files.sh"

dir="$root/run/certs"
if [[ "${1:-}" == --dir ]]; then
  dir="$2"
elif [[ $# -gt 0 ]]; then
  echo "usage: $0 [--dir <dir>]" >&2
  exit 2
fi

domain="${PF_DOMAIN:-localhost}"
if [[ ! "$domain" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$ ]]; then
  echo "gen_certs: PF_DOMAIN must be a host name or IPv4 address" >&2
  exit 2
fi

if [[ -e "$dir/ca.pem" || -e "$dir/caddy" || -e "$dir/postgres" || -e "$dir/ca" ]]; then
  echo "gen_certs: $dir already holds certificates; refusing to overwrite (nothing changed)" >&2
  exit 1
fi
pf_secret_preflight

mkdir -p "$dir"
chmod 0755 "$dir"
umask 077
work="$(mktemp -d "$dir/.stage.XXXXXX")"
trap 'rm -rf "$work"' EXIT

san="DNS:localhost,IP:127.0.0.1"
if [[ "$domain" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  [[ "$domain" == 127.0.0.1 ]] || san="$san,IP:$domain"
elif [[ "$domain" != localhost ]]; then
  san="$san,DNS:$domain"
fi

eckey() {
  openssl ecparam -name prime256v1 -genkey -noout -out "$1" 2>/dev/null
}

cat >"$work/ca.ext" <<'EOF'
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
EOF

eckey "$work/ca.key"
openssl req -new -key "$work/ca.key" -subj "/CN=PrivateForge local CA" -out "$work/ca.csr"
openssl x509 -req -in "$work/ca.csr" -signkey "$work/ca.key" -days 3650 -sha256 \
  -extfile "$work/ca.ext" -out "$work/ca.pem" 2>/dev/null

leaf() {
  local name="$1" cn="$2" altnames="$3"
  cat >"$work/$name.ext" <<EOF
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
subjectAltName = $altnames
EOF
  eckey "$work/$name.key"
  openssl req -new -key "$work/$name.key" -subj "/CN=$cn" -out "$work/$name.csr"
  openssl x509 -req -in "$work/$name.csr" -CA "$work/ca.pem" -CAkey "$work/ca.key" \
    -CAcreateserial -days 397 -sha256 -extfile "$work/$name.ext" \
    -out "$work/$name.crt" 2>/dev/null
}

leaf caddy localhost "$san"
leaf postgres postgres "DNS:postgres"

mkdir -p "$dir/ca" "$dir/caddy" "$dir/postgres"
chmod 0700 "$dir/ca"
chmod 0755 "$dir/caddy" "$dir/postgres"
install -m 0400 "$work/ca.key" "$dir/ca/ca.key"
install -m 0444 "$work/ca.pem" "$dir/ca.pem"
cat "$work/caddy.crt" "$work/ca.pem" >"$dir/caddy/fullchain.pem"
chmod 0444 "$dir/caddy/fullchain.pem"
cp "$work/caddy.key" "$dir/caddy/key.pem"
pf_secret_finish "$dir/caddy/key.pem"
install -m 0444 "$work/postgres.crt" "$dir/postgres/server.crt"
cp "$work/postgres.key" "$dir/postgres/server.key"
pf_secret_finish "$dir/postgres/server.key"
# The public CA travels with the postgres server pair: database clients
# (backend, tests) mount this directory read-only for TLS verify-full.
install -m 0444 "$work/ca.pem" "$dir/postgres/ca.pem"
echo "gen_certs: CA and server certificates written to $dir (SAN caddy: $san)"
