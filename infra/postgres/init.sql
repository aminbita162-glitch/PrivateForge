-- PrivateForge database bootstrap (Phase 3 D1). Runs once, as the superuser, on an
-- empty data directory. Extensions are created by the superuser (migrations only
-- assert their presence, C2); template1 receives them as well so any database
-- created later starts with them. Roles get their passwords from init_roles.sh.
\set ON_ERROR_STOP on

CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE ROLE pf_owner LOGIN NOSUPERUSER NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE pf_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
-- Maintenance reads (scripts/reconcile.sh, Phase 10 D3); no login, no password.
CREATE ROLE pf_readonly NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

\connect template1
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS vector;

-- Application database (C2): owned by pf_owner, the migration role. Extensions
-- are inherited from template1; migration 0001 asserts their presence.
CREATE DATABASE pf OWNER pf_owner;
