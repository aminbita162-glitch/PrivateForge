"""ChatStore on PostgreSQL (C2 chat core). Runs as pf_app with bound parameters only."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Select, delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.crypto.columns import Sealed
from app.db.advisory import session_unlock, try_session_lock
from app.db.models import metadata
from app.services.chat.states import TERMINAL, Status
from app.services.chat.store import (
    ConversationRecord,
    Exchange,
    IdempotencyRecord,
    MessageRecord,
    ProjectDefaults,
    RecoveryPoint,
    Release,
    SealedText,
)

_CONVERSATIONS: Final = metadata.tables["conversations"]
_MESSAGES: Final = metadata.tables["messages"]
_CHUNKS: Final = metadata.tables["message_chunks"]
_KEYS: Final = metadata.tables["idempotency_keys"]
_PROMPTS: Final = metadata.tables["system_prompts"]
_PROJECTS: Final = metadata.tables["projects"]
_ATTACHMENTS: Final = metadata.tables["attachments"]

_CONVERSATION_ROWS: Final = select(
    *(_CONVERSATIONS.c[name] for name in ConversationRecord.__dataclass_fields__)
).where(_CONVERSATIONS.c.deleted_at.is_(None))
_MESSAGE_ROWS: Final = select(*(_MESSAGES.c[name] for name in MessageRecord.__dataclass_fields__))
_KEY_ROWS: Final = select(*(_KEYS.c[name] for name in IdempotencyRecord.__dataclass_fields__))


def _values(row: ConversationRecord | MessageRecord | IdempotencyRecord) -> dict[str, Any]:
    return {name: getattr(row, name) for name in row.__dataclass_fields__}


class SqlChatStore:
    """`lock_engine` has no pool: every conversation lock lives on its own connection."""

    def __init__(self, engine: AsyncEngine, lock_engine: AsyncEngine) -> None:
        self._engine = engine
        self._lock_engine = lock_engine

    async def _all(self, query: Select[Any]) -> list[dict[str, Any]]:
        async with self._engine.connect() as conn:
            return [dict(row) for row in (await conn.execute(query)).mappings()]

    # -- conversations -------------------------------------------------------

    async def insert_conversation(self, row: ConversationRecord) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(insert(_CONVERSATIONS).values(_values(row)))

    async def conversation(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> ConversationRecord | None:
        rows = await self._all(
            _CONVERSATION_ROWS.where(
                _CONVERSATIONS.c.id == conversation_id, _CONVERSATIONS.c.user_id == user_id
            )
        )
        return ConversationRecord(**rows[0]) if rows else None

    async def sensitivity(self, conversation_id: uuid.UUID) -> str | None:
        rows = await self._all(_CONVERSATION_ROWS.where(_CONVERSATIONS.c.id == conversation_id))
        return str(rows[0]["sensitivity"]) if rows else None

    async def raise_sensitivity(self, conversation_id: uuid.UUID, old: str, new: str) -> bool:
        query = (
            update(_CONVERSATIONS)
            .where(_CONVERSATIONS.c.id == conversation_id, _CONVERSATIONS.c.sensitivity == old)
            .values(sensitivity=new)
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def project_defaults(
        self, user_id: uuid.UUID, project_id: uuid.UUID
    ) -> ProjectDefaults | None:
        query = select(_PROJECTS.c.default_sensitivity, _PROJECTS.c.default_profile_id).where(
            _PROJECTS.c.id == project_id, _PROJECTS.c.user_id == user_id
        )
        async with self._engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return None if row is None else ProjectDefaults(row[0], row[1])

    async def conversations(self, user_id: uuid.UUID) -> list[ConversationRecord]:
        query = _CONVERSATION_ROWS.where(_CONVERSATIONS.c.user_id == user_id).order_by(
            _CONVERSATIONS.c.updated_at.desc(), _CONVERSATIONS.c.id.desc()
        )
        return [ConversationRecord(**row) for row in await self._all(query)]

    async def update_conversation(
        self, conversation_id: uuid.UUID, values: Mapping[str, object]
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                update(_CONVERSATIONS)
                .where(_CONVERSATIONS.c.id == conversation_id)
                .values(dict(values))
            )

    # -- messages ------------------------------------------------------------

    async def messages(self, conversation_id: uuid.UUID) -> list[MessageRecord]:
        query = _MESSAGE_ROWS.where(_MESSAGES.c.conversation_id == conversation_id).order_by(
            _MESSAGES.c.created_at, _MESSAGES.c.id
        )
        return [MessageRecord(**row) for row in await self._all(query)]

    async def message(self, user_id: uuid.UUID, message_id: uuid.UUID) -> MessageRecord | None:
        rows = await self._all(
            _MESSAGE_ROWS.join(
                _CONVERSATIONS, _CONVERSATIONS.c.id == _MESSAGES.c.conversation_id
            ).where(
                _MESSAGES.c.id == message_id,
                _CONVERSATIONS.c.user_id == user_id,
                _CONVERSATIONS.c.deleted_at.is_(None),
            )
        )
        return MessageRecord(**rows[0]) if rows else None

    async def recent_recovery_points(self, user_id: uuid.UUID, limit: int) -> list[RecoveryPoint]:
        query = (
            select(_MESSAGES.c.id, _MESSAGES.c.conversation_id, _MESSAGES.c.completed_at)
            .join(_CONVERSATIONS, _CONVERSATIONS.c.id == _MESSAGES.c.conversation_id)
            .where(
                _CONVERSATIONS.c.user_id == user_id,
                _CONVERSATIONS.c.deleted_at.is_(None),
                _MESSAGES.c.role == "assistant",
                _MESSAGES.c.status == Status.COMPLETED.value,
                _MESSAGES.c.completed_at.is_not(None),
            )
            .order_by(_MESSAGES.c.completed_at.desc(), _MESSAGES.c.id.desc())
            .limit(limit)
        )
        return [RecoveryPoint(**row) for row in await self._all(query)]

    async def attachments(self, conversation_id: uuid.UUID) -> dict[uuid.UUID, list[uuid.UUID]]:
        query = (
            select(_ATTACHMENTS.c.message_id, _ATTACHMENTS.c.file_id)
            .join(_MESSAGES, _MESSAGES.c.id == _ATTACHMENTS.c.message_id)
            .where(_MESSAGES.c.conversation_id == conversation_id)
            .order_by(_ATTACHMENTS.c.file_id)
        )
        found: dict[uuid.UUID, list[uuid.UUID]] = {}
        for row in await self._all(query):
            found.setdefault(row["message_id"], []).append(row["file_id"])
        return found

    async def purge_conversation(
        self, conversation_id: uuid.UUID, user_id: uuid.UUID | None
    ) -> bool:
        query = delete(_CONVERSATIONS).where(_CONVERSATIONS.c.id == conversation_id)
        if user_id is not None:
            query = query.where(_CONVERSATIONS.c.user_id == user_id)
        async with self._engine.begin() as conn:
            return (await conn.execute(query)).rowcount == 1

    async def instructions(self, conversation: ConversationRecord) -> list[SealedText]:
        found: list[SealedText] = []
        for table, column, row_id in (
            (_PROMPTS, "content_enc", conversation.system_prompt_id),
            (_PROJECTS, "instructions_enc", conversation.project_id),
        ):
            if row_id is None:
                continue
            for row in await self._all(select(table.c[column]).where(table.c.id == row_id)):
                if row[column] is not None:
                    found.append(SealedText(table.name, column, row_id, row[column]))
        return found

    async def insert_first_message(self, message: MessageRecord) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(insert(_MESSAGES).values(_values(message)))
            await conn.execute(
                update(_CONVERSATIONS)
                .where(_CONVERSATIONS.c.id == message.conversation_id)
                .values(active_leaf_id=message.id, updated_at=message.created_at)
            )

    async def create_exchange(self, exchange: Exchange) -> None:
        answer, key = exchange.answer, exchange.idempotency
        async with self._engine.begin() as conn:
            if exchange.question is not None:
                await conn.execute(insert(_MESSAGES).values(_values(exchange.question)))
                if exchange.attachments:
                    question_id = exchange.question.id
                    rows = [
                        {"message_id": question_id, "file_id": item}
                        for item in exchange.attachments
                    ]
                    await conn.execute(insert(_ATTACHMENTS), rows)
            await conn.execute(insert(_MESSAGES).values(_values(answer)))
            await conn.execute(
                update(_CONVERSATIONS)
                .where(_CONVERSATIONS.c.id == answer.conversation_id)
                .values(active_leaf_id=answer.id, updated_at=answer.created_at)
            )
            await conn.execute(
                delete(_KEYS).where(
                    _KEYS.c.user_id == key.user_id,
                    _KEYS.c.key == key.key,
                    _KEYS.c.expires_at <= key.created_at,
                )
            )
            await conn.execute(insert(_KEYS).values(_values(key)))

    async def compare_and_set(
        self, message_id: uuid.UUID, old: Status, new: Status, values: Mapping[str, object]
    ) -> bool:
        async with self._engine.begin() as conn:
            result = await conn.execute(
                update(_MESSAGES)
                .where(_MESSAGES.c.id == message_id, _MESSAGES.c.status == old.value)
                .values(**values, status=new.value)
            )
            return result.rowcount == 1

    async def unfinished(self, before: datetime) -> list[MessageRecord]:
        final = [status.value for status in TERMINAL]
        query = _MESSAGE_ROWS.where(
            _MESSAGES.c.status.not_in(final), _MESSAGES.c.created_at < before
        ).order_by(_MESSAGES.c.created_at, _MESSAGES.c.id)
        return [MessageRecord(**row) for row in await self._all(query)]

    async def insert_chunk(self, message_id: uuid.UUID, seq: int, delta: Sealed) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                insert(_CHUNKS).values(message_id=message_id, seq=seq, delta_enc=delta)
            )

    async def chunks(self, message_id: uuid.UUID) -> list[tuple[int, Sealed]]:
        query = (
            select(_CHUNKS.c.seq, _CHUNKS.c.delta_enc)
            .where(_CHUNKS.c.message_id == message_id)
            .order_by(_CHUNKS.c.seq)
        )
        return [(row["seq"], row["delta_enc"]) for row in await self._all(query)]

    # -- idempotency and locks -------------------------------------------------

    async def idempotency(
        self, user_id: uuid.UUID, key: str, now: datetime
    ) -> IdempotencyRecord | None:
        rows = await self._all(
            _KEY_ROWS.where(
                _KEYS.c.user_id == user_id, _KEYS.c.key == key, _KEYS.c.expires_at > now
            )
        )
        return IdempotencyRecord(**rows[0]) if rows else None

    async def lock_conversation(self, conversation_id: uuid.UUID) -> Release | None:
        key = f"conversation:{conversation_id}"
        # Autocommit: the lock belongs to the session, no transaction stays open meanwhile.
        conn = await self._lock_engine.connect()
        locked = False
        try:
            await conn.execution_options(isolation_level="AUTOCOMMIT")
            locked = await try_session_lock(conn, key)
        finally:
            if not locked:
                await conn.close()
        if not locked:
            return None

        async def release() -> None:
            try:
                await session_unlock(conn, key)
            finally:
                await conn.close()

        return release
