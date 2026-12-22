"""Column encryption helpers for the data layer (D3).

A *_enc column is written only as a Sealed value produced here: sealing needs
(table, column, row_id, dek_id), so the AAD of C3 is always built from the row's
real location. app.db.pgtypes.SealedColumn (the type of every *_enc column)
refuses anything that is not a Sealed instance, so plaintext cannot reach the
database through the ORM or SQLAlchemy Core.

Rows with a composite primary key (message_chunks, pseudonym_map) use a
deterministic UUIDv5 of the parent id and the key part as row_id
(composite_row_id), so ciphertexts cannot be swapped between sibling rows.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Final

from app.core.crypto import aead
from app.core.crypto.registry import KeyService

#: JSON values stored in EncryptedJSON columns.
type JSONValue = bool | int | float | str | list[JSONValue] | dict[str, JSONValue] | None


class Sealed:
    """A ciphertext in the C3 format (header checked, not yet authenticated)."""

    __slots__ = ("_blob",)

    def __init__(self, blob: bytes) -> None:
        aead.parse_header(blob)
        self._blob = bytes(blob)

    @property
    def blob(self) -> bytes:
        return self._blob

    @property
    def dek_id(self) -> int:
        return aead.parse_header(self._blob).dek_id

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Sealed) and other._blob == self._blob

    def __hash__(self) -> int:
        return hash(self._blob)

    def __repr__(self) -> str:
        return f"Sealed(<{len(self._blob)} bytes>)"


@dataclass(frozen=True)
class ColumnRef:
    """Where a value lives: everything the AAD needs."""

    table: str
    column: str
    row_id: uuid.UUID
    dek_id: int

    def __post_init__(self) -> None:
        aead.check_identifier(self.table)
        aead.check_identifier(self.column)
        aead.check_dek_id(self.dek_id)


_COMPOSITE_NAMESPACE: Final = uuid.UUID("00000000-0000-0000-0000-000000000000")


def composite_row_id(parent: uuid.UUID, part: int | str) -> uuid.UUID:
    """16-byte row id for a composite key (parent uuid + seq / placeholder)."""
    return uuid.uuid5(parent, f"{type(part).__name__}:{part}")


class EncryptedBytes:
    """bytes <-> Sealed."""

    @staticmethod
    async def seal(keys: KeyService, ref: ColumnRef, value: bytes) -> Sealed:
        blob = await keys.seal(
            dek_id=ref.dek_id,
            table=ref.table,
            column=ref.column,
            row_id=ref.row_id,
            plaintext=value,
        )
        return Sealed(blob)

    @staticmethod
    def open(
        keys: KeyService, *, table: str, column: str, row_id: uuid.UUID, sealed: Sealed
    ) -> bytes:
        return keys.open(table=table, column=column, row_id=row_id, blob=sealed.blob)


class EncryptedText:
    """str (UTF-8) <-> Sealed."""

    @staticmethod
    async def seal(keys: KeyService, ref: ColumnRef, value: str) -> Sealed:
        return await EncryptedBytes.seal(keys, ref, value.encode("utf-8"))

    @staticmethod
    def open(
        keys: KeyService, *, table: str, column: str, row_id: uuid.UUID, sealed: Sealed
    ) -> str:
        raw = EncryptedBytes.open(keys, table=table, column=column, row_id=row_id, sealed=sealed)
        return raw.decode("utf-8")


class EncryptedJSON:
    """JSON value (canonical encoding) <-> Sealed."""

    @staticmethod
    async def seal(keys: KeyService, ref: ColumnRef, value: JSONValue) -> Sealed:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return await EncryptedBytes.seal(keys, ref, encoded.encode("utf-8"))

    @staticmethod
    def open(
        keys: KeyService, *, table: str, column: str, row_id: uuid.UUID, sealed: Sealed
    ) -> JSONValue:
        raw = EncryptedBytes.open(keys, table=table, column=column, row_id=row_id, sealed=sealed)
        decoded: JSONValue = json.loads(raw.decode("utf-8"))
        return decoded
