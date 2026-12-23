"""Stable placeholders of a conversation (C7 class P), stored encrypted with its DEK.

A text is masked against an in-memory book of the conversation. New placeholders are stored
before the masked text is handed out; when another process took a number in the meantime,
nothing is stored and the work runs again on the fresh mapping.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from app.core.crypto.columns import ColumnRef, EncryptedText, Sealed, composite_row_id
from app.core.crypto.registry import KeyService
from app.services.auth.throttle import KeyedLocks
from app.services.privacy.engine import PII_KINDS

_TABLE: Final = "pseudonym_map"
_COLUMN: Final = "original_enc"
_ATTEMPTS: Final = 5


@dataclass(frozen=True)
class PseudonymRow:
    placeholder: str
    kind: str
    original_enc: Sealed


class PseudonymStore(Protocol):
    """Rows of pseudonym_map."""

    async def pseudonyms(self, conversation_id: uuid.UUID) -> list[PseudonymRow]: ...

    async def add_pseudonyms(
        self, conversation_id: uuid.UUID, rows: Sequence[PseudonymRow]
    ) -> bool:
        """Insert all rows or none; False when a placeholder exists already."""
        ...


class PseudonymConflictError(Exception):
    """Another process kept taking the numbers: nothing may be sent."""


@dataclass
class PseudonymBook:
    """The mapping of one conversation in memory; its repr never shows a value."""

    _by_value: dict[tuple[str, str], str] = field(default_factory=dict, repr=False)
    _originals: dict[str, str] = field(default_factory=dict, repr=False)
    _last: dict[str, int] = field(default_factory=dict, repr=False)
    _new: list[tuple[str, str, str]] = field(default_factory=list, repr=False)

    def load(self, placeholder: str, kind: str, value: str) -> None:
        """Take over a stored row."""
        number = int(placeholder.removeprefix(f"<{kind}_").removesuffix(">"))
        self._by_value[kind, value] = placeholder
        self._originals[placeholder] = value
        self._last[kind] = max(number, self._last.get(kind, 0))

    def placeholder(self, kind: str, value: str) -> str:
        """Return the placeholder of a value; a new value gets the next number of its kind."""
        known = self._by_value.get((kind, value))
        if known is not None:
            return known
        if kind not in PII_KINDS:
            message = "unknown placeholder kind"
            raise ValueError(message)
        placeholder = f"<{kind}_{self._last.get(kind, 0) + 1}>"
        self.load(placeholder, kind, value)
        self._new.append((placeholder, kind, value))
        return placeholder

    def original(self, placeholder: str) -> str | None:
        """Return the value of a placeholder of this conversation."""
        return self._originals.get(placeholder)

    def added(self) -> list[tuple[str, str, str]]:
        """Return (placeholder, kind, value) of everything that is not stored yet."""
        return list(self._new)


class PseudonymService:
    def __init__(self, store: PseudonymStore, keys: KeyService) -> None:
        self._store = store
        self._keys = keys
        self._locks = KeyedLocks()

    async def book(self, conversation_id: uuid.UUID) -> PseudonymBook:
        """Load the stored mapping of a conversation."""
        await self._keys.conversation_dek(conversation_id)
        book = PseudonymBook()
        for row in await self._store.pseudonyms(conversation_id):
            value = EncryptedText.open(
                self._keys,
                table=_TABLE,
                column=_COLUMN,
                row_id=composite_row_id(conversation_id, row.placeholder),
                sealed=row.original_enc,
            )
            book.load(row.placeholder, row.kind, value)
        return book

    async def apply[T](
        self, conversation_id: uuid.UUID, work: Callable[[PseudonymBook], T]
    ) -> tuple[T, PseudonymBook]:
        """Run `work` on the mapping and store its new placeholders before returning."""
        async with self._locks.hold(str(conversation_id)):
            for _ in range(_ATTEMPTS):
                book = await self.book(conversation_id)
                result = work(book)
                rows = await self._seal(conversation_id, book.added())
                if not rows or await self._store.add_pseudonyms(conversation_id, rows):
                    return result, book
        raise PseudonymConflictError

    async def _seal(
        self, conversation_id: uuid.UUID, added: Sequence[tuple[str, str, str]]
    ) -> list[PseudonymRow]:
        if not added:
            return []
        dek_id = await self._keys.conversation_dek(conversation_id)
        rows: list[PseudonymRow] = []
        for placeholder, kind, value in added:
            row_id = composite_row_id(conversation_id, placeholder)
            ref = ColumnRef(_TABLE, _COLUMN, row_id, dek_id)
            sealed = await EncryptedText.seal(self._keys, ref, value)
            rows.append(PseudonymRow(placeholder, kind, sealed))
        return rows
