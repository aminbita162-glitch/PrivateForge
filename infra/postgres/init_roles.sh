#!/usr/bin/env bash
# Sets the passwords of pf_owner and pf_app from the db_password secret (Phase 3 D1).
# Runs once from /docker-entrypoint-initdb.d after init.sql. The value travels only
# through the environment of psql (psql \getenv) and is never echoed or logged
# (log_statement is off during initialisation).
set -euo pipefail
secret=/run/secrets/db_password
if [[ ! -s "$secret" ]]; then
  echo "init_roles: db_password secret missing or empty" >&2
  exit 1
fi
PF_INIT_DB_PASSWORD="$(cat "$secret")"
export PF_INIT_DB_PASSWORD
psql -v ON_ERROR_STOP=1 --no-psqlrc --quiet --username postgres --dbname postgres <<'SQL'
\getenv pf_pw PF_INIT_DB_PASSWORD
SET log_statement = 'none';
ALTER ROLE pf_owner PASSWORD :'pf_pw';
ALTER ROLE pf_app PASSWORD :'pf_pw';
SQL
unset PF_INIT_DB_PASSWORD
echo "init_roles: role passwords set"
