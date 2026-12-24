"""Column types used by the schema (C2): citext, vector and the sealed *_enc type.

These are minimal column-type declarations so migrations and model metadata
render and compare the same DDL; no pgvector Python package is part of the
B5 stack. They contain no logic beyond rendering the type name.

Registering them in the PostgreSQL dialect's ischema_names makes reflection
return these types instead of an unrecognized-type warning, so the schema
drift check (G32) can compare citext/vector columns.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects import postgresql as pg_dialects
from sqlalchemy.engine import Dialect
from sqlalchemy.types import LargeBinary, TypeDecorator, UserDefinedType

from app.core.crypto.columns import Sealed


class CITEXT(UserDefinedType[str]):
    """The citext extension type (case-insensitive text)."""

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:  # noqa: ANN401 - supertype signature
        return "CITEXT"


class VECTOR(UserDefinedType[bytes]):
    """The pgvector embedding type with a fixed dimension (1024, C2)."""

    cache_ok = True

    def __init__(self, dimension: int) -> None:
        if dimension <= 0:
            msg = "vector dimension must be positive"
            raise ValueError(msg)
        self.dimension = dimension

    def get_col_spec(self, **kw: Any) -> str:  # noqa: ANN401 - supertype signature
        return f"VECTOR({self.dimension})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, VECTOR) and other.dimension == self.dimension

    def __hash__(self) -> int:
        return hash((VECTOR, self.dimension))


# Reflection support: the PostgreSQL dialect looks up extension types by name.
pg_base = pg_dialects.base
pg_base.ischema_names["citext"] = CITEXT
pg_base.ischema_names["vector"] = VECTOR


class PlaintextRefusedError(TypeError):
    """A *_enc column received a value that did not come from the crypto layer."""


class SealedColumn(TypeDecorator[Sealed]):
    """bytea holding a C3 ciphertext; binds ONLY Sealed values (Phase 5 D3).

    The database type is plain bytea (LargeBinary), so DDL and the drift gate are
    unchanged. Raw bytes or str are refused at bind time: no content column can
    be written without the crypto layer (app.core.crypto.columns).
    """

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: object, dialect: Dialect) -> bytes | None:
        if value is None:
            return None
        if not isinstance(value, Sealed):
            msg = "*_enc columns accept only Sealed values from app.core.crypto.columns"
            raise PlaintextRefusedError(msg)
        return value.blob

    def process_result_value(self, value: object, dialect: Dialect) -> Sealed | None:
        if value is None:
            return None
        if not isinstance(value, bytes | bytearray | memoryview):
            msg = "unexpected database value for a sealed column"
            raise PlaintextRefusedError(msg)
        return Sealed(bytes(value))
