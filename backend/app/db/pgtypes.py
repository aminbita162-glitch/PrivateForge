"""PostgreSQL extension types used by the schema (C2): citext and vector.

These are minimal column-type declarations so migrations and model metadata
render and compare the same DDL; no pgvector Python package is part of the
B5 stack. They contain no logic beyond rendering the type name.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.types import UserDefinedType


class CITEXT(UserDefinedType[str]):
    """The citext extension type (case-insensitive text)."""

    def get_col_spec(self, **kw: Any) -> str:  # noqa: ANN401 - supertype signature
        return "CITEXT"


class VECTOR(UserDefinedType[bytes]):
    """The pgvector embedding type with a fixed dimension (1024, C2)."""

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
