"""What an embedding model is (C9, ADR-030): names, prefixes and limits. No model runs here.

Vectors are made in the worker only (app.workers.encoder). The name of the model is stored with
every vector; vectors of another model are never compared, and the worker makes them again.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

#: Fixed by the schema (C2) for every model, the fake one included.
DIMENSION: Final = 1024
VECTOR_BYTES: Final = DIMENSION * 4
_NORM_TOLERANCE: Final = 0.01


@dataclass(frozen=True)
class EmbeddingModel:
    """`minimum`: cosine similarity below which a text has nothing to do with the question."""

    name: str
    pooling: Literal["cls", "mean"]
    minimum: float
    #: Text in front of a question and of a stored text, when the model was trained with one.
    question_prefix: str = ""
    passage_prefix: str = ""
    max_tokens: int = 1024


BGE_M3: Final = EmbeddingModel("bge-m3-int8", "cls", 0.45)
E5_LARGE: Final = EmbeddingModel(
    "multilingual-e5-large-int8", "mean", 0.78, "query: ", "passage: ", max_tokens=512
)
#: Deterministic vectors from words and letters, for tests and CI; refused in production.
FAKE: Final = EmbeddingModel("fake-1024", "mean", 0.1)
MODELS: Final = {model.name: model for model in (BGE_M3, E5_LARGE, FAKE)}


def pack(vector: Sequence[float]) -> bytes:
    return struct.pack(f"<{DIMENSION}f", *vector)


def unpack(raw: bytes) -> list[float]:
    """The numbers of one vector; ValueError unless it is a unit vector of the right size."""
    if len(raw) != VECTOR_BYTES:
        msg = "a vector has the wrong size"
        raise ValueError(msg)
    values = list(struct.unpack(f"<{DIMENSION}f", raw))
    if not abs(math.sqrt(sum(value * value for value in values)) - 1) < _NORM_TOLERANCE:
        msg = "a vector is not normalized"
        raise ValueError(msg)
    return values


def literal(raw: bytes) -> str:
    """The text form of pgvector."""
    return "[" + ",".join(f"{value:.7g}" for value in unpack(raw)) + "]"
