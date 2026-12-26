#!/usr/bin/env bash
# PostgreSQL wrapper entrypoint (Phase 3 D1). Copies the server TLS key pair from the
# read-only certificate mount into a private tmpfs directory owned by the database
# user (PostgreSQL refuses keys with group/world access), then hands over to the
# image entrypoint with TLS on, the pg_hba.conf of this repository and WAL archiving for the
# backup (infra/postgres/backup.sh, Phase 16 D1).
set -euo pipefail
umask 077
src=/certs
dst=/run/pf-tls
mkdir -p "$dst"
install -m 0600 "$src/server.crt" "$dst/server.crt"
install -m 0600 "$src/server.key" "$dst/server.key"
exec docker-entrypoint.sh postgres \
  -c ssl=on \
  -c ssl_cert_file="$dst/server.crt" \
  -c ssl_key_file="$dst/server.key" \
  -c ssl_min_protocol_version=TLSv1.3 \
  -c password_encryption=scram-sha-256 \
  -c hba_file=/pf/pg_hba.conf \
  -c archive_mode=on \
  -c "archive_command=/pf/backup.sh archive %p %f" \
  -c listen_addresses='*'
