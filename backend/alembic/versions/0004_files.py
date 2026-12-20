"""Migration 0004: files, quarantine queue, attachments, image approvals (C2).

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _run(*statements: str) -> None:
    for statement in statements:
        op.execute(statement)


def upgrade() -> None:
    _run(
        """
        CREATE TABLE files (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users,
            key_scope text NOT NULL,
            conversation_id uuid REFERENCES conversations ON DELETE CASCADE,
            object_key text UNIQUE NOT NULL,
            sha256 bytea NOT NULL,
            mime text NOT NULL,
            size bigint NOT NULL,
            original_name_enc bytea,
            scan_status text NOT NULL DEFAULT 'PENDING',
            scan_engine text NOT NULL DEFAULT 'sandbox-only',
            parse_status text NOT NULL DEFAULT 'PENDING',
            ocr_text_enc bytea,
            derived_from uuid REFERENCES files,
            created_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz,
            CONSTRAINT ck_files_key_scope CHECK (key_scope IN ('conversation','user_global')),
            CONSTRAINT ck_files_scan_status CHECK (
                scan_status IN ('PENDING','CLEAN','INFECTED','ERROR')),
            CONSTRAINT ck_files_scan_engine CHECK (scan_engine IN ('clamav','sandbox-only')),
            CONSTRAINT ck_files_scope_conversation CHECK (
                (key_scope = 'conversation') = (conversation_id IS NOT NULL))
        )
        """,
        """
        CREATE TABLE object_purge_queue (
            object_key text PRIMARY KEY,
            enqueued_at timestamptz NOT NULL DEFAULT now()
        )
        """,
        # C2: trigger AFTER DELETE ON files filling object_purge_queue.
        """
        CREATE FUNCTION pf_files_purge_queue() RETURNS trigger AS $$
        BEGIN
            INSERT INTO object_purge_queue(object_key) VALUES (OLD.object_key)
                ON CONFLICT DO NOTHING;
            RETURN OLD;
        END
        $$ LANGUAGE plpgsql
        """,
        "CREATE TRIGGER files_purge_queue AFTER DELETE ON files"
        " FOR EACH ROW EXECUTE FUNCTION pf_files_purge_queue()",
        """
        CREATE TABLE attachments (
            message_id uuid REFERENCES messages ON DELETE CASCADE,
            file_id uuid REFERENCES files,
            PRIMARY KEY (message_id, file_id)
        )
        """,
        """
        CREATE TABLE image_approvals (
            id uuid PRIMARY KEY,
            message_id uuid NOT NULL REFERENCES messages ON DELETE CASCADE,
            file_id uuid NOT NULL REFERENCES files,
            sanitized_sha256 bytea NOT NULL,
            state text NOT NULL,
            expires_at timestamptz NOT NULL,
            decided_at timestamptz,
            CONSTRAINT ck_image_approvals_state CHECK (
                state IN ('PENDING','APPROVED','REJECTED','EXPIRED','CONSUMED'))
        )
        """,
    )


def downgrade() -> None:
    _run(
        "DROP TABLE image_approvals",
        "DROP TABLE attachments",
        "DROP TRIGGER files_purge_queue ON files",
        "DROP FUNCTION pf_files_purge_queue",
        "DROP TABLE object_purge_queue",
        "DROP TABLE files",
    )
