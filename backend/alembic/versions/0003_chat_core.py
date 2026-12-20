"""Migration 0003: chat core tables and model profile seeds (C2).

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# Seed rows (B7): four profiles, all DISABLED, model_id 'UNSET', no prices.
# The owner sets model_id and prices later through pfctl; the CHECK constraint
# refuses enabling until then.
SEED_PROFILES = [
    ("0188a9d0-733c-7ae2-9d02-3c9700e2a101", "Fast", "openai"),
    ("0188a9d0-733c-7ae2-9d02-3c9700e2a102", "Standard", "openai"),
    ("0188a9d0-733c-7ae2-9d02-3c9700e2a103", "Reasoning", "openai"),
    ("0188a9d0-733c-7ae2-9d02-3c9700e2a104", "Local", "local"),
]


def _run(*statements: str) -> None:
    for statement in statements:
        op.execute(statement)


def upgrade() -> None:
    _run(
        """
        CREATE TABLE model_profiles (
            id uuid PRIMARY KEY,
            display_name text NOT NULL,
            provider text NOT NULL,
            api_flavor text,
            model_id text NOT NULL DEFAULT 'UNSET',
            params jsonb NOT NULL DEFAULT '{}',
            supports_vision boolean,
            supports_tools boolean,
            context_window int,
            price_in numeric(12,8),
            price_out numeric(12,8),
            is_enabled boolean NOT NULL DEFAULT false,
            sort_order int,
            CONSTRAINT ck_model_profiles_provider CHECK (provider IN ('openai','local')),
            CONSTRAINT ck_model_profiles_enable CHECK (
                NOT is_enabled OR (model_id <> 'UNSET' AND context_window IS NOT NULL
                AND (provider = 'local' OR (price_in IS NOT NULL AND price_out IS NOT NULL))))
        )
        """,
        """
        CREATE TABLE system_prompts (
            id uuid PRIMARY KEY,
            user_id uuid REFERENCES users,
            name text,
            content_enc bytea,
            is_default boolean NOT NULL DEFAULT false
        )
        """,
        """
        CREATE TABLE projects (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            name_enc bytea NOT NULL,
            instructions_enc bytea,
            default_profile_id uuid REFERENCES model_profiles,
            default_sensitivity text NOT NULL DEFAULT 'SENSITIVE',
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_projects_default_sensitivity CHECK (
                default_sensitivity IN ('PUBLIC','SENSITIVE','LOCAL_ONLY'))
        )
        """,
        """
        CREATE TABLE conversations (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users,
            project_id uuid REFERENCES projects ON DELETE SET NULL,
            title_enc bytea,
            sensitivity text NOT NULL,
            model_profile_id uuid REFERENCES model_profiles,
            system_prompt_id uuid REFERENCES system_prompts,
            active_leaf_id uuid,
            pinned boolean NOT NULL DEFAULT false,
            archived boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz,
            CONSTRAINT ck_conversations_sensitivity CHECK (
                sensitivity IN ('PUBLIC','SENSITIVE','LOCAL_ONLY'))
        )
        """,
        """
        CREATE TABLE conversation_keys (
            conversation_id uuid NOT NULL REFERENCES conversations ON DELETE CASCADE,
            key_version int NOT NULL,
            dek_wrapped bytea NOT NULL,
            kek_id int NOT NULL,
            dek_id int GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL,
            retired_at timestamptz,
            PRIMARY KEY (conversation_id, key_version)
        )
        """,
        """
        CREATE TABLE messages (
            id uuid PRIMARY KEY,
            conversation_id uuid NOT NULL REFERENCES conversations ON DELETE CASCADE,
            parent_id uuid REFERENCES messages ON DELETE CASCADE,
            branch_index int NOT NULL DEFAULT 0,
            role text NOT NULL,
            content_enc bytea NOT NULL,
            key_version int NOT NULL,
            status text NOT NULL,
            error_code text,
            model_profile_id uuid REFERENCES model_profiles,
            tokens_in int,
            tokens_out int,
            cost_usd numeric(12,6),
            created_at timestamptz NOT NULL DEFAULT now(),
            completed_at timestamptz,
            CONSTRAINT uq_messages_parent_branch UNIQUE (parent_id, branch_index),
            CONSTRAINT ck_messages_role CHECK (role IN ('user','assistant','system','tool')),
            CONSTRAINT ck_messages_status CHECK (status IN ('CREATED','PRIVACY_CHECK',
                'AWAITING_APPROVAL','QUEUED','STREAMING','COMPLETED','PARTIAL',
                'CANCELLED','FAILED'))
        )
        """,
        "CREATE INDEX ix_messages_conversation_id_created_at"
        " ON messages (conversation_id, created_at)",
        "CREATE INDEX ix_messages_parent_id ON messages (parent_id)",
        "CREATE UNIQUE INDEX uq_messages_root_branch"
        " ON messages (conversation_id, branch_index) WHERE parent_id IS NULL",
        # C2: active_leaf_id FK is deferrable so a conversation and its first
        # message can be inserted in one transaction.
        "ALTER TABLE conversations ADD CONSTRAINT fk_active_leaf"
        " FOREIGN KEY (active_leaf_id) REFERENCES messages(id)"
        " DEFERRABLE INITIALLY DEFERRED",
        """
        CREATE TABLE message_chunks (
            message_id uuid REFERENCES messages ON DELETE CASCADE,
            seq int,
            delta_enc bytea NOT NULL,
            PRIMARY KEY (message_id, seq)
        )
        """,
        """
        CREATE TABLE idempotency_keys (
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            key text NOT NULL,
            request_hash bytea NOT NULL,
            response_message_id uuid REFERENCES messages ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            PRIMARY KEY (user_id, key),
            CONSTRAINT ck_idempotency_keys_key_length CHECK (length(key) BETWEEN 16 AND 128)
        )
        """,
        "CREATE INDEX ix_idempotency_keys_expires_at ON idempotency_keys (expires_at)",
    )
    for profile_id, display_name, provider in SEED_PROFILES:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO model_profiles (id, display_name, provider, params, is_enabled)"
                " VALUES (:id, :display_name, :provider, '{}'::jsonb, false)"
            ),
            {"id": profile_id, "display_name": display_name, "provider": provider},
        )


def downgrade() -> None:
    _run(
        "DROP TABLE idempotency_keys",
        "DROP TABLE message_chunks",
        "ALTER TABLE conversations DROP CONSTRAINT fk_active_leaf",
        "DROP TABLE messages",
        "DROP TABLE conversation_keys",
        "DROP TABLE conversations",
        "DROP TABLE projects",
        "DROP TABLE system_prompts",
        "DROP TABLE model_profiles",
    )
