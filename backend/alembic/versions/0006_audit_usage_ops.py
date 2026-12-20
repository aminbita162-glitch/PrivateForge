"""Migration 0006: audit, usage and ops tables; grants for pf_app (C2).

Revision ID: 0006
Revises: 0005
"""

from __future__ import annotations

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

# Tables pf_app may only SELECT and INSERT on (C2).
AUDIT_TABLES = ("audit_log", "egress_audit", "audit_checkpoints")
# All application tables of migrations 0001-0006 except the audit trio.
APP_TABLES = (
    "users",
    "recovery_codes",
    "sessions",
    "preauth_tokens",
    "auth_throttle",
    "key_registry",
    "model_profiles",
    "system_prompts",
    "projects",
    "conversations",
    "conversation_keys",
    "messages",
    "message_chunks",
    "idempotency_keys",
    "files",
    "object_purge_queue",
    "attachments",
    "image_approvals",
    "pseudonym_map",
    "user_settings",
    "memory_items",
    "documents",
    "project_files",
    "doc_chunks",
    "usage_ledger",
    "jobs",
    "pending_operations",
    "budget_state",
)
SEQUENCES = (
    "key_registry_id_seq",
    "conversation_keys_dek_id_seq",
    "usage_ledger_id_seq",
    "egress_audit_id_seq",
    "audit_log_id_seq",
    "audit_checkpoints_id_seq",
)


def _run(*statements: str) -> None:
    for statement in statements:
        op.execute(statement)


def upgrade() -> None:
    _run(
        """
        CREATE TABLE usage_ledger (
            id bigserial PRIMARY KEY,
            user_id uuid,
            ts timestamptz,
            model_profile_id uuid,
            tokens_in int,
            tokens_out int,
            cost_usd numeric(12,6)
        )
        """,
        """
        CREATE TABLE egress_audit (
            id bigserial PRIMARY KEY,
            ts timestamptz NOT NULL,
            conversation_id uuid REFERENCES conversations ON DELETE SET NULL,
            provider text,
            model_id text,
            sensitivity text,
            redaction_counts jsonb,
            payload_sha256 bytea,
            status text,
            policy_version text,
            ruleset_hash bytea,
            sanitized_image_sha256 bytea[],
            attest_key_id int,
            attestation bytea
        )
        """,
        "CREATE INDEX ix_egress_audit_ts ON egress_audit (ts)",
        """
        CREATE TABLE audit_log (
            id bigserial PRIMARY KEY,
            ts timestamptz NOT NULL,
            actor uuid,
            action text NOT NULL,
            target text,
            ip_hash bytea,
            prev_hash bytea,
            row_hash bytea NOT NULL
        )
        """,
        "CREATE INDEX ix_audit_log_ts ON audit_log (ts)",
        """
        CREATE TABLE audit_checkpoints (
            id bigserial PRIMARY KEY,
            chain text NOT NULL,
            last_deleted_id bigint NOT NULL,
            chain_hash bytea NOT NULL,
            ts timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_audit_checkpoints_chain CHECK (chain IN ('audit_log','egress_audit'))
        )
        """,
        """
        CREATE TABLE jobs (
            id uuid PRIMARY KEY,
            kind text,
            payload_enc bytea,
            state text,
            attempts int NOT NULL DEFAULT 0,
            run_at timestamptz,
            locked_by text,
            locked_at timestamptz,
            last_error text
        )
        """,
        "CREATE INDEX ix_jobs_state_run_at ON jobs (state, run_at)",
        """
        CREATE TABLE pending_operations (
            id uuid PRIMARY KEY,
            kind text NOT NULL,
            requested_at timestamptz NOT NULL,
            executes_at timestamptz NOT NULL,
            state text NOT NULL,
            nonce bytea NOT NULL,
            signature bytea,
            requested_by uuid REFERENCES users,
            params_hash bytea NOT NULL,
            CONSTRAINT ck_pending_operations_state CHECK (
                state IN ('PENDING','CANCELLED','AUTHORIZED','EXECUTED','EXPIRED'))
        )
        """,
        """
        CREATE TABLE budget_state (
            window text NOT NULL,
            window_start timestamptz NOT NULL,
            spent_usd numeric(12,6) NOT NULL DEFAULT 0,
            reserved_usd numeric(12,6) NOT NULL DEFAULT 0,
            PRIMARY KEY (window, window_start)
        )
        """,
    )
    grants = [
        # pf_app: full DML on application tables (C2).
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO pf_app"
        for table in APP_TABLES
    ]
    grants += [
        f"GRANT SELECT, INSERT ON {table} TO pf_app" for table in AUDIT_TABLES
    ]
    grants += [f"REVOKE UPDATE, DELETE ON {table} FROM pf_app" for table in AUDIT_TABLES]
    grants += [
        f"GRANT USAGE ON SEQUENCE {sequence} TO pf_app" for sequence in SEQUENCES
    ]
    _run(
        *grants,
        "ALTER DEFAULT PRIVILEGES FOR ROLE pf_owner IN SCHEMA public"
        " GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO pf_app",
        "ALTER DEFAULT PRIVILEGES FOR ROLE pf_owner IN SCHEMA public"
        " GRANT USAGE ON SEQUENCES TO pf_app",
    )


def downgrade() -> None:
    _run(
        "ALTER DEFAULT PRIVILEGES FOR ROLE pf_owner IN SCHEMA public"
        " REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM pf_app",
        "ALTER DEFAULT PRIVILEGES FOR ROLE pf_owner IN SCHEMA public"
        " REVOKE USAGE ON SEQUENCES FROM pf_app",
        "REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM pf_app",
        "REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM pf_app",
        "DROP TABLE budget_state",
        "DROP TABLE pending_operations",
        "DROP TABLE jobs",
        "DROP TABLE audit_checkpoints",
        "DROP TABLE audit_log",
        "DROP TABLE egress_audit",
        "DROP TABLE usage_ledger",
    )
