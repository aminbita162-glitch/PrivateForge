"""SQL implementation of the KeyStore protocol on key_registry / conversation_keys (C2, C3).

Runs as pf_app with parameterized SQL only (R-065). Every dek_id is drawn from
the conversation_keys identity sequence so global and conversation keys share
one id space; conversation keys are inserted with OVERRIDING SYSTEM VALUE
because the id is needed for the wrap AAD before the row exists.

Writes that wrap a key under a KEK first lock the active KEK check row
(FOR SHARE) and require it to name that KEK; pfctl keys rotate-kek locks the
same row FOR UPDATE. A process still holding a rotated KEK therefore cannot add
keys that the new KEK could not open (StaleKekError).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.crypto.registry import (
    KIND_KEK_CHECK,
    ConversationKeyRow,
    RegistryInconsistentError,
    RegistryRow,
    StaleKekError,
)

_NEXT_DEK_ID = "SELECT nextval(pg_get_serial_sequence('conversation_keys', 'dek_id'))"


async def _require_active_kek(conn: AsyncConnection, kek_id: int) -> None:
    result = await conn.execute(
        text("SELECT kek_id FROM key_registry WHERE kind = :kind AND retired_at IS NULL FOR SHARE"),
        {"kind": KIND_KEK_CHECK},
    )
    active = [int(row[0]) for row in result]
    if active != [kek_id]:
        raise StaleKekError


def _conversation_rows(result: Iterable[Any]) -> list[ConversationKeyRow]:
    rows: list[ConversationKeyRow] = []
    for conversation_id, key_version, kek_id, dek_id, wrapped, retired in result:
        if not isinstance(conversation_id, uuid.UUID):
            raise RegistryInconsistentError
        rows.append(
            ConversationKeyRow(
                conversation_id=conversation_id,
                key_version=int(key_version),
                kek_id=int(kek_id),
                dek_id=int(dek_id),
                dek_wrapped=bytes(wrapped),
                retired=bool(retired),
            )
        )
    return rows


_CONVERSATION_COLUMNS = (
    "SELECT conversation_id, key_version, kek_id, dek_id, dek_wrapped, retired_at IS NOT NULL"
    " FROM conversation_keys"
)


class SqlKeyStore:
    """KeyStore on the live database (one transaction per mutating call)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def registry_rows(self) -> list[RegistryRow]:
        async with self._engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT kind, kek_id, dek_id, wrapped, enc_count, retired_at IS NOT NULL"
                    " FROM key_registry ORDER BY id"
                )
            )
            rows: list[RegistryRow] = []
            for kind, kek_id, dek_id, wrapped, enc_count, retired in result:
                rows.append(
                    RegistryRow(
                        kind=str(kind),
                        kek_id=int(kek_id),
                        dek_id=None if dek_id is None else int(dek_id),
                        wrapped=bytes(wrapped),
                        enc_count=int(enc_count),
                        retired=bool(retired),
                    )
                )
            return rows

    async def next_dek_id(self) -> int:
        async with self._engine.begin() as conn:
            return int((await conn.execute(text(_NEXT_DEK_ID))).scalar_one())

    async def insert_registry(
        self, rows: Sequence[RegistryRow], *, retire_kinds: Sequence[str], active_kek_id: int | None
    ) -> None:
        async with self._engine.begin() as conn:
            if active_kek_id is not None:
                await _require_active_kek(conn, active_kek_id)
            for kind in retire_kinds:
                await conn.execute(
                    text(
                        "UPDATE key_registry SET retired_at = now()"
                        " WHERE kind = :kind AND retired_at IS NULL"
                    ),
                    {"kind": kind},
                )
            for row in rows:
                await conn.execute(
                    text(
                        "INSERT INTO key_registry (kind, kek_id, dek_id, wrapped, enc_count)"
                        " VALUES (:kind, :kek_id, :dek_id, :wrapped, :enc_count)"
                    ),
                    {
                        "kind": row.kind,
                        "kek_id": row.kek_id,
                        "dek_id": row.dek_id,
                        "wrapped": row.wrapped,
                        "enc_count": row.enc_count,
                    },
                )

    async def set_enc_counts(self, counts: Mapping[int, int]) -> None:
        async with self._engine.begin() as conn:
            for dek_id, value in counts.items():
                await conn.execute(
                    text(
                        "UPDATE key_registry SET enc_count = GREATEST(enc_count, :value)"
                        " WHERE dek_id = :dek_id"
                    ),
                    {"dek_id": dek_id, "value": value},
                )

    async def conversation_keys(self, conversation_id: uuid.UUID) -> list[ConversationKeyRow]:
        async with self._engine.connect() as conn:
            result = await conn.execute(
                text(_CONVERSATION_COLUMNS + " WHERE conversation_id = :id ORDER BY key_version"),
                {"id": conversation_id},
            )
            return _conversation_rows(result)

    async def all_conversation_keys(self) -> list[ConversationKeyRow]:
        async with self._engine.connect() as conn:
            result = await conn.execute(
                text(_CONVERSATION_COLUMNS + " ORDER BY conversation_id, key_version")
            )
            return _conversation_rows(result)

    async def insert_conversation_key(self, row: ConversationKeyRow) -> None:
        async with self._engine.begin() as conn:
            await _require_active_kek(conn, row.kek_id)
            await conn.execute(
                text(
                    "UPDATE conversation_keys SET retired_at = now()"
                    " WHERE conversation_id = :id AND retired_at IS NULL"
                ),
                {"id": row.conversation_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO conversation_keys"
                    " (conversation_id, key_version, dek_wrapped, kek_id, dek_id)"
                    " OVERRIDING SYSTEM VALUE"
                    " VALUES (:id, :version, :wrapped, :kek_id, :dek_id)"
                ),
                {
                    "id": row.conversation_id,
                    "version": row.key_version,
                    "wrapped": row.dek_wrapped,
                    "kek_id": row.kek_id,
                    "dek_id": row.dek_id,
                },
            )

    async def apply_kek_rotation(
        self,
        *,
        old_kek_id: int,
        new_kek_id: int,
        new_check: bytes,
        registry_wrapped: Mapping[int, bytes],
        conversation_wrapped: Mapping[int, bytes],
    ) -> None:
        async with self._engine.begin() as conn:
            locked = await conn.execute(
                text(
                    "SELECT kek_id FROM key_registry"
                    " WHERE kind = :kind AND retired_at IS NULL FOR UPDATE"
                ),
                {"kind": KIND_KEK_CHECK},
            )
            if [int(r[0]) for r in locked] != [old_kek_id]:
                raise StaleKekError
            live_registry = {
                int(r[0])
                for r in await conn.execute(
                    text("SELECT dek_id FROM key_registry WHERE dek_id IS NOT NULL FOR UPDATE")
                )
            }
            live_conversation = {
                int(r[0])
                for r in await conn.execute(text("SELECT dek_id FROM conversation_keys FOR UPDATE"))
            }
            # Keys added or removed since the plan was made: refuse, nothing changes.
            if live_registry != set(registry_wrapped) or not live_conversation <= set(
                conversation_wrapped
            ):
                raise RegistryInconsistentError
            for dek_id, wrapped in registry_wrapped.items():
                await conn.execute(
                    text("UPDATE key_registry SET wrapped = :w, kek_id = :k WHERE dek_id = :d"),
                    {"w": wrapped, "k": new_kek_id, "d": dek_id},
                )
            for dek_id in sorted(live_conversation):
                await conn.execute(
                    text(
                        "UPDATE conversation_keys SET dek_wrapped = :w, kek_id = :k"
                        " WHERE dek_id = :d"
                    ),
                    {"w": conversation_wrapped[dek_id], "k": new_kek_id, "d": dek_id},
                )
            await conn.execute(
                text(
                    "UPDATE key_registry SET retired_at = now()"
                    " WHERE kind = :kind AND retired_at IS NULL"
                ),
                {"kind": KIND_KEK_CHECK},
            )
            await conn.execute(
                text(
                    "INSERT INTO key_registry (kind, kek_id, dek_id, wrapped)"
                    " VALUES (:kind, :kek_id, NULL, :wrapped)"
                ),
                {"kind": KIND_KEK_CHECK, "kek_id": new_kek_id, "wrapped": new_check},
            )
