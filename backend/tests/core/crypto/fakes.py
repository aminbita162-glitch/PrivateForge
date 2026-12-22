"""In-memory KeyStore: the protocol twin of app.db.keystore.SqlKeyStore.

Unit tests of the key service (and of pfctl key commands) run against this
store; the SQL implementation itself is covered by the database suite in
tests/crypto (compose postgres). The semantics mirror SqlKeyStore exactly,
including the consistency refusals, so rotation tests prove real behavior.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace

from app.core.crypto.registry import (
    KIND_KEK_CHECK,
    ConversationKeyRow,
    RegistryInconsistentError,
    RegistryRow,
    StaleKekError,
)


class MemoryKeyStore:
    """KeyStore protocol over plain lists; one logical transaction per call."""

    def __init__(self) -> None:
        self._registry: list[RegistryRow] = []
        self._conversations: dict[uuid.UUID, list[ConversationKeyRow]] = {}
        self._next = 0

    async def registry_rows(self) -> list[RegistryRow]:
        return list(self._registry)

    async def next_dek_id(self) -> int:
        self._next += 1
        return self._next

    async def insert_registry(
        self,
        rows: Sequence[RegistryRow],
        *,
        retire_kinds: Sequence[str],
        active_kek_id: int | None,
    ) -> None:
        if active_kek_id is not None:
            active = sorted(
                r.kek_id for r in self._registry if r.kind == KIND_KEK_CHECK and not r.retired
            )
            if active != [active_kek_id]:
                raise StaleKekError
        updated: list[RegistryRow] = []
        for row in self._registry:
            if row.kind in retire_kinds and not row.retired:
                updated.append(replace(row, retired=True))
            else:
                updated.append(row)
        self._registry = updated + list(rows)

    async def set_enc_counts(self, counts: Mapping[int, int]) -> None:
        self._registry = [
            (
                replace(row, enc_count=max(row.enc_count, counts[row.dek_id]))
                if row.dek_id is not None and row.dek_id in counts
                else row
            )
            for row in self._registry
        ]

    async def conversation_keys(self, conversation_id: uuid.UUID) -> list[ConversationKeyRow]:
        return list(self._conversations.get(conversation_id, ()))

    async def all_conversation_keys(self) -> list[ConversationKeyRow]:
        return [row for rows in self._conversations.values() for row in rows]

    async def insert_conversation_key(self, row: ConversationKeyRow) -> None:
        active = [r.kek_id for r in self._registry if r.kind == KIND_KEK_CHECK and not r.retired]
        if active != [row.kek_id]:
            raise StaleKekError
        rows = self._conversations.setdefault(row.conversation_id, [])
        self._conversations[row.conversation_id] = [
            replace(existing, retired=True) if not existing.retired else existing
            for existing in rows
        ] + [row]

    async def apply_kek_rotation(
        self,
        *,
        old_kek_id: int,
        new_kek_id: int,
        new_check: bytes,
        registry_wrapped: Mapping[int, bytes],
        conversation_wrapped: Mapping[int, bytes],
    ) -> None:
        active = [r.kek_id for r in self._registry if r.kind == KIND_KEK_CHECK and not r.retired]
        if active != [old_kek_id]:
            raise StaleKekError
        live_registry = {r.dek_id for r in self._registry if r.dek_id is not None}
        live_conversation = {r.dek_id for r in await self.all_conversation_keys()}
        if live_registry != set(registry_wrapped) or not live_conversation <= set(
            conversation_wrapped
        ):
            raise RegistryInconsistentError
        self._registry = [
            (
                replace(row, kek_id=new_kek_id, wrapped=registry_wrapped[row.dek_id])
                if row.dek_id is not None
                else row
            )
            for row in self._registry
        ]
        for conversation_id, rows in self._conversations.items():
            self._conversations[conversation_id] = [
                replace(row, kek_id=new_kek_id, dek_wrapped=conversation_wrapped[row.dek_id])
                for row in rows
            ]
        self._registry = [
            replace(row, retired=True) if row.kind == KIND_KEK_CHECK and not row.retired else row
            for row in self._registry
        ]
        self._registry.append(RegistryRow(KIND_KEK_CHECK, new_kek_id, None, new_check))

    async def drop_conversation(self, conversation_id: uuid.UUID) -> None:
        """Simulate the ON DELETE CASCADE that removes the conversation's DEKs."""
        self._conversations.pop(conversation_id, None)
