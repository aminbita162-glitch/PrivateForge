"""The split of the weights (ADR-030) with the real runtime and a model of a few kilobytes."""

from __future__ import annotations

import importlib
import io
import struct
from pathlib import Path

import pytest

from app.services.rag.embedding import BGE_M3, DIMENSION, E5_LARGE, VECTOR_BYTES, unpack
from app.workers.encoder import MODEL_FILE, TOKENIZER_FILE, WEIGHTS_FILE, load
from app.workers.splitmodel import main

VOCABULARY = 40
TEXTS = ["the boiler valve", "a valve"]


def _number(value: int) -> bytes:
    found = b""
    while value > 0x7F:
        found += bytes([value & 0x7F | 0x80])
        value >>= 7
    return found + bytes([value])


def _field(number: int, value: int | bytes) -> bytes:
    """One field of a protobuf message; the package that writes models is not a dependency."""
    if isinstance(value, int):
        return _number(number << 3) + _number(value)
    return _number(number << 3 | 2) + _number(len(value)) + value


def _tensor_info(name: bytes, kind: int) -> bytes:
    dimensions = b"".join(_field(1, _field(2, axis)) for axis in (b"batch", b"length"))
    if kind == 1:
        dimensions += _field(1, _field(1, DIMENSION))
    tensor = _field(1, kind) + _field(2, dimensions)
    return _field(1, name) + _field(2, _field(1, tensor))


def tiny_model() -> bytes:
    """One lookup of a vector for each token, with the inputs and the output of the real models."""
    rows = VOCABULARY * DIMENSION
    weights = struct.pack(f"<{rows}f", *((at * 7919 % 1009) / 1009 - 0.5 for at in range(rows)))
    tensor = _field(1, VOCABULARY) + _field(1, DIMENSION) + _field(2, 1)
    tensor += _field(8, b"weights") + _field(9, weights)
    node = _field(1, b"weights") + _field(1, b"input_ids") + _field(2, b"states")
    graph = _field(1, node + _field(4, b"Gather")) + _field(2, b"tiny") + _field(5, tensor)
    graph += _field(11, _tensor_info(b"input_ids", 7))
    graph += _field(11, _tensor_info(b"attention_mask", 7)) + _field(12, _tensor_info(b"states", 1))
    return _field(1, 8) + _field(8, _field(1, b"") + _field(2, 17)) + _field(7, graph)


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    pieces = io.BytesIO()
    importlib.import_module("sentencepiece").SentencePieceTrainer.train(
        sentence_iterator=iter([*TEXTS, "the valve of the boiler"] * 4),
        model_writer=pieces,
        vocab_size=VOCABULARY - 10,
        hard_vocab_limit=False,
        minloglevel=2,
    )
    (tmp_path / TOKENIZER_FILE).write_bytes(pieces.getvalue())
    (tmp_path / MODEL_FILE).write_bytes(tiny_model())
    return tmp_path


@pytest.mark.parametrize("name", [BGE_M3.name, E5_LARGE.name])
def test_the_weights_move_and_the_vectors_stay_the_same(directory: Path, name: str) -> None:
    before = load(name, directory).encode(TEXTS, question=False)
    out = directory / "split"
    out.mkdir()
    assert main([str(directory / MODEL_FILE), str(out)]) == 0
    assert (out / WEIGHTS_FILE).stat().st_size >= VOCABULARY * VECTOR_BYTES
    assert (out / MODEL_FILE).stat().st_size < VECTOR_BYTES
    (directory / TOKENIZER_FILE).rename(out / TOKENIZER_FILE)
    after = load(name, out).encode(TEXTS, question=False)
    assert after == before
    assert all(len(unpack(vector)) == DIMENSION for vector in after)
    # "cls" takes the first token, and in this model that is the same for every text.
    assert (after[0] != after[1]) == (name == E5_LARGE.name)
