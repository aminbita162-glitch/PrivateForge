"""Migration 0005: privacy and RAG tables (C2).

Revision ID: 0005
Revises: 0004
"""

from __future__ import annotations

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _run(*statements: str) -> None:
    for statement in statements:
        op.execute(statement)


def upgrade() -> None:
    _run(
        """
        CREATE TABLE pseudonym_map (
            conversation_id uuid REFERENCES conversations ON DELETE CASCADE,
            placeholder text,
            kind text NOT NULL,
            original_enc bytea NOT NULL,
            PRIMARY KEY (conversation_id, placeholder)
        )
        """,
        """
        CREATE TABLE user_settings (
            user_id uuid PRIMARY KEY REFERENCES users ON DELETE CASCADE,
            settings_enc bytea NOT NULL
        )
        """,
        """
        CREATE TABLE memory_items (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            content_enc bytea NOT NULL,
            embedding vector(1024),
            embedding_model text,
            source text,
            enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz DEFAULT now()
        )
        """,
        """
        CREATE TABLE documents (
            id uuid PRIMARY KEY,
            user_id uuid REFERENCES users,
            file_id uuid REFERENCES files ON DELETE CASCADE,
            title_enc bytea,
            status text
        )
        """,
        """
        CREATE TABLE project_files (
            project_id uuid REFERENCES projects ON DELETE CASCADE,
            document_id uuid REFERENCES documents ON DELETE CASCADE,
            PRIMARY KEY (project_id, document_id)
        )
        """,
        """
        CREATE TABLE doc_chunks (
            id uuid PRIMARY KEY,
            document_id uuid REFERENCES documents ON DELETE CASCADE,
            idx int,
            text_enc bytea NOT NULL,
            embedding vector(1024),
            embedding_model text,
            meta jsonb,
            CONSTRAINT uq_doc_chunks_document_idx UNIQUE (document_id, idx)
        )
        """,
        "CREATE INDEX ix_memory_items_embedding ON memory_items USING hnsw"
        " (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)",
        "CREATE INDEX ix_doc_chunks_embedding ON doc_chunks USING hnsw"
        " (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)",
    )


def downgrade() -> None:
    _run(
        "DROP INDEX ix_doc_chunks_embedding",
        "DROP INDEX ix_memory_items_embedding",
        "DROP TABLE doc_chunks",
        "DROP TABLE project_files",
        "DROP TABLE documents",
        "DROP TABLE memory_items",
        "DROP TABLE user_settings",
        "DROP TABLE pseudonym_map",
    )
