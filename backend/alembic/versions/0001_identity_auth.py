"""Migration 0001: identity and auth tables (C2).

Revision ID: 0001
Revises: -
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _run(*statements: str) -> None:
    for statement in statements:
        op.execute(statement)


def upgrade() -> None:
    _run(
        # C2: extensions are created by the postgres init script as superuser;
        # migrations only assert their presence.
        "DO $$ BEGIN"
        "  IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'citext')"
        "  THEN RAISE EXCEPTION 'extension citext is required'; END IF;"
        "  IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
        "  THEN RAISE EXCEPTION 'extension vector is required'; END IF;"
        "END $$",
        """
        CREATE TABLE users (
            id uuid PRIMARY KEY,
            email citext UNIQUE NOT NULL,
            password_hash text NOT NULL,
            must_change_password boolean NOT NULL DEFAULT true,
            totp_secret_enc bytea,
            totp_enabled boolean NOT NULL DEFAULT false,
            totp_last_step bigint NOT NULL DEFAULT 0,
            role text NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            last_login_at timestamptz,
            CONSTRAINT ck_users_role CHECK (role IN ('owner','admin','user'))
        )
        """,
        """
        CREATE TABLE recovery_codes (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            code_hash text NOT NULL,
            used_at timestamptz,
            CONSTRAINT uq_recovery_codes_user_code UNIQUE (user_id, code_hash)
        )
        """,
        """
        CREATE TABLE sessions (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            token_hash bytea UNIQUE NOT NULL,
            csrf_seed bytea NOT NULL,
            ip_hash bytea,
            ua_hash bytea,
            created_at timestamptz NOT NULL DEFAULT now(),
            last_seen_at timestamptz NOT NULL,
            idle_expires_at timestamptz NOT NULL,
            abs_expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            reauth_until timestamptz,
            reauth_scope text
        )
        """,
        """
        CREATE TABLE preauth_tokens (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            token_hash bytea UNIQUE NOT NULL,
            ip_hash bytea,
            ua_hash bytea,
            expires_at timestamptz NOT NULL,
            used_at timestamptz
        )
        """,
        """
        CREATE TABLE auth_throttle (
            key text PRIMARY KEY,
            failures int NOT NULL,
            locked_until timestamptz,
            updated_at timestamptz NOT NULL
        )
        """,
    )


def downgrade() -> None:
    _run(
        "DROP TABLE auth_throttle",
        "DROP TABLE preauth_tokens",
        "DROP TABLE sessions",
        "DROP TABLE recovery_codes",
        "DROP TABLE users",
    )
