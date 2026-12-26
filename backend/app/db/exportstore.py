"""ExportStore on PostgreSQL (Phase 16 D4)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock
from app.core.crypto.registry import KeyService
from app.db.auditlog import SqlAuditLog
from app.db.chatstore import SqlChatStore
from app.db.models import metadata
from app.db.projectstore import SqlProjectStore
from app.db.ragstore import SqlRagStore
from app.services.chat.store import ConversationRecord, MessageRecord
from app.services.export.service import ExportParts
from app.services.export.store import Table
from app.services.files.store import SCAN_CLEAN, FileRecord
from app.services.files.vault import Vault

_FILES: Final = metadata.tables["files"]
_CONVERSATIONS: Final = metadata.tables["conversations"]
_MESSAGES: Final = metadata.tables["messages"]
_ATTACHMENTS: Final = metadata.tables["attachments"]


class SqlExportStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def files(self, user_id: uuid.UUID) -> list[FileRecord]:
        query = (
            select(*(_FILES.c[name] for name in FileRecord.__dataclass_fields__))
            .where(
                _FILES.c.user_id == user_id,
                _FILES.c.scan_status == SCAN_CLEAN,
                _FILES.c.derived_from.is_(None),
            )
            .order_by(_FILES.c.id)
        )
        async with self._engine.connect() as conn:
            return [FileRecord(**row) for row in (await conn.execute(query)).mappings()]

    async def owner_of(self, table: Table, row_id: uuid.UUID) -> uuid.UUID | None:
        rows = metadata.tables[table]
        async with self._engine.connect() as conn:
            query = select(rows.c.user_id).where(rows.c.id == row_id)
            owner: uuid.UUID | None = (await conn.execute(query)).scalar_one_or_none()
        return owner

    async def is_deleted(self, conversation_id: uuid.UUID) -> bool:
        query = select(_CONVERSATIONS.c.id).where(
            _CONVERSATIONS.c.id == conversation_id, _CONVERSATIONS.c.deleted_at.is_not(None)
        )
        async with self._engine.connect() as conn:
            return (await conn.execute(query)).first() is not None

    async def add_messages(
        self, conversation: ConversationRecord, rows: Sequence[MessageRecord]
    ) -> None:
        values = [{name: getattr(row, name) for name in row.__dataclass_fields__} for row in rows]
        change = (
            update(_CONVERSATIONS)
            .where(_CONVERSATIONS.c.id == conversation.id)
            .values(title_enc=conversation.title_enc, active_leaf_id=conversation.active_leaf_id)
        )
        async with self._engine.begin() as conn:
            for value in values:
                await conn.execute(insert(_MESSAGES).values(value))
            await conn.execute(change)

    async def attach(self, file_id: uuid.UUID, message_ids: Sequence[uuid.UUID]) -> None:
        if not message_ids:
            return
        rows = [{"message_id": message_id, "file_id": file_id} for message_id in message_ids]
        async with self._engine.begin() as conn:
            await conn.execute(upsert(_ATTACHMENTS).values(rows).on_conflict_do_nothing())


def export_parts(
    engine: AsyncEngine, clock: Clock, keys: KeyService, files_dir: Path
) -> ExportParts:
    """The stores behind export and import, for the backend and for pfctl."""
    return ExportParts(
        store=SqlExportStore(engine),
        # No conversation is locked here, so the store needs no engine for that.
        chat=SqlChatStore(engine, engine),
        projects=SqlProjectStore(engine),
        memory=SqlRagStore(engine),
        keys=keys,
        vault=Vault(files_dir, keys),
        audit=SqlAuditLog(engine, clock),
        clock=clock,
    )
