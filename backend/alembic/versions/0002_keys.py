"""Migration 0002: key registry (C2).

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _run(*statements: str) -> None:
    for statement in statements:
        op.execute(statement)


def upgrade() -> None:
    _run(
        """
        CREATE TABLE key_registry (
            id serial PRIMARY KEY,
            kind text NOT NULL,
            kek_id int NOT NULL,
            dek_id int UNIQUE,
            wrapped bytea NOT NULL,
            enc_count bigint NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            retired_at timestamptz,
            CONSTRAINT ck_key_registry_kind CHECK (kind IN ('KEK_CHECK','DEK_GLOBAL','K_AUDIT'))
        )
        """
    )


def downgrade() -> None:
    _run("DROP TABLE key_registry")
