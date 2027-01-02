"""Store archived copies with their project.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE files
            ADD COLUMN archive_project_id uuid REFERENCES projects(id) ON DELETE CASCADE,
            ADD COLUMN archive_source_id uuid,
            ADD CONSTRAINT ck_files_archive_scope CHECK (
                (archive_project_id IS NULL AND archive_source_id IS NULL)
                OR (archive_project_id IS NOT NULL AND archive_source_id IS NOT NULL
                    AND conversation_id IS NULL)
            ),
            ADD CONSTRAINT uq_files_archive_source UNIQUE (archive_project_id, archive_source_id)
        """)


def downgrade() -> None:
    op.execute("DELETE FROM files WHERE archive_project_id IS NOT NULL")
    op.execute("ALTER TABLE files DROP COLUMN archive_project_id, DROP COLUMN archive_source_id")
