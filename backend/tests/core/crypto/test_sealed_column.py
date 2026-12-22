"""The SealedColumn database type (D3): plaintext can never reach a *_enc column."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from typing import cast

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Dialect

from app.core.crypto import aead
from app.core.crypto.aead import KEY_BYTES, Location
from app.core.crypto.columns import Sealed
from app.db.models import Message
from app.db.pgtypes import PlaintextRefusedError, SealedColumn

ROW = uuid.uuid4()


def _dialect() -> Dialect:
    factory = cast("Callable[[], Dialect]", postgresql.dialect)
    return factory()


def _sealed() -> Sealed:
    key = os.urandom(KEY_BYTES)
    location = Location(table="messages", column="content_enc", row_id=ROW)
    return Sealed(aead.encrypt(key, kek_id=1, dek_id=5, location=location, plaintext=b"value"))


def test_bind_param_accepts_only_sealed_values() -> None:
    column = SealedColumn()
    dialect = _dialect()
    sealed = _sealed()
    assert column.process_bind_param(sealed, dialect) == sealed.blob
    assert column.process_bind_param(None, dialect) is None
    with pytest.raises(PlaintextRefusedError):
        column.process_bind_param(b"raw plaintext bytes", dialect)
    with pytest.raises(PlaintextRefusedError):
        column.process_bind_param("raw plaintext str", dialect)
    with pytest.raises(PlaintextRefusedError):
        column.process_bind_param(42, dialect)


def test_result_value_wraps_bytes_into_sealed() -> None:
    column = SealedColumn()
    dialect = _dialect()
    sealed = _sealed()
    assert column.process_result_value(None, dialect) is None
    wrapped = column.process_result_value(sealed.blob, dialect)
    assert isinstance(wrapped, Sealed)
    assert wrapped == sealed
    assert column.process_result_value(bytearray(sealed.blob), dialect) == sealed
    with pytest.raises(PlaintextRefusedError):
        column.process_result_value("a string", dialect)


def test_database_type_stays_bytea() -> None:
    """The DDL is plain bytea, so migrations and the drift gate are unchanged."""
    column = SealedColumn()
    compiled = column.compile(dialect=_dialect())
    assert compiled.upper().startswith("BYTEA")


def test_sealed_column_is_used_by_every_enc_column() -> None:
    """Non-vacuity: the ORM model types are really SealedColumn (D3)."""
    assert isinstance(Message.__table__.c.content_enc.type, SealedColumn)
