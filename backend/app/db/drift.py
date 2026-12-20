"""Schema drift check (G32): alembic autogenerate must see no difference.

Compares the live database with the model metadata (app.db.models). An empty
result means migrations and models agree; any entry is drift and must be
fixed in the source (R-020: never by weakening the comparison).
"""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import metadata


def _diff(sync_conn: Connection) -> list[object]:
    context = MigrationContext.configure(
        sync_conn, opts={"compare_type": True, "compare_server_default": False}
    )
    return list(compare_metadata(context, metadata))


async def schema_drift(engine: AsyncEngine) -> list[str]:
    """Return the rendered autogenerate diff between the database and the models."""
    async with engine.connect() as conn:
        diffs = await conn.run_sync(_diff)
    return [str(diff) for diff in diffs]
