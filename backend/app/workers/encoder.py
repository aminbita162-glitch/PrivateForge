"""Embedding models (Phase 13 D1). They run in a child process of the worker, see embedhost.

OnnxEncoder reads an int8 model and its tokenizer from a directory that scripts/fetch_models.sh
filled (R-073). FakeEncoder has the same interface and needs no file: texts that share words or
word parts get similar vectors, which is enough to test everything around the model.
"""

from __future__ import annotations

import hashlib
import importlib
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, Protocol

import numpy as np

from app.services.rag.analyzer import tokens
from app.services.rag.embedding import DIMENSION, FAKE, MODELS, EmbeddingModel, pack

MODEL_FILE: Final = "model.onnx"
#: Mapped, not copied into memory (app.workers.splitmodel).
WEIGHTS_FILE: Final = "model.data"
TOKENIZER_FILE: Final = "sentencepiece.bpe.model"
#: Texts of one run. Padding makes mixed lengths expensive, and memory grows with the batch.
BATCH: Final = 4
#: Ids of XLM-RoBERTa, the base of both candidates: its own order for the special tokens.
_BOS, _PAD, _EOS, _UNK = 0, 1, 2, 3
_OFFSET: Final = 1
_GRAM: Final = 4


class Encoder(Protocol):
    model: EmbeddingModel

    def encode(self, texts: Sequence[str], *, question: bool) -> list[bytes]:
        """One packed unit vector for each text."""
        ...


class FakeEncoder:
    model = FAKE

    def encode(self, texts: Sequence[str], *, question: bool) -> list[bytes]:
        return [self._vector(text) for text in texts]

    @staticmethod
    def _vector(text: str) -> bytes:
        sums = [0.0] * DIMENSION
        for word in tokens(text):
            padded = f" {word} "
            grams = [padded[at : at + _GRAM] for at in range(max(len(padded) - _GRAM + 1, 1))]
            for feature, weight in ((word, 1.0), *((gram, 0.5) for gram in grams)):
                digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
                place = int.from_bytes(digest[:4]) % DIMENSION
                sums[place] += weight if digest[4] & 1 else -weight
        norm = math.sqrt(sum(value * value for value in sums))
        if not norm:
            return pack([1.0, *[0.0] * (DIMENSION - 1)])
        return pack([value / norm for value in sums])


class OnnxEncoder:
    def __init__(self, model: EmbeddingModel, directory: Path) -> None:
        # Both libraries have no type stubs; what is used of them is small.
        runtime = importlib.import_module("onnxruntime")
        sentencepiece = importlib.import_module("sentencepiece")
        self.model = model
        self._pieces: Any = sentencepiece.SentencePieceProcessor(
            model_file=str(directory / TOKENIZER_FILE)
        )
        options = runtime.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        # The arena keeps the largest batch for ever; the worker has 1 GB (C8).
        options.enable_cpu_mem_arena = False
        # Repacked weights would be a second copy in memory; the mapped file is used as it is.
        options.add_session_config_entry("session.disable_prepacking", "1")
        self._session: Any = runtime.InferenceSession(
            str(directory / MODEL_FILE), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {item.name for item in self._session.get_inputs()}

    def encode(self, texts: Sequence[str], *, question: bool) -> list[bytes]:
        found: list[bytes] = []
        for start in range(0, len(texts), BATCH):
            found += self._batch(
                [self._ids(text, question) for text in texts[start : start + BATCH]]
            )
        return found

    def _ids(self, text: str, question: bool) -> list[int]:
        prefix = self.model.question_prefix if question else self.model.passage_prefix
        pieces: list[int] = self._pieces.encode(prefix + text)
        room = self.model.max_tokens - 2
        # Piece 0 of the file is "unknown"; the model has its own number for it.
        return [_BOS, *(piece + _OFFSET if piece else _UNK for piece in pieces[:room]), _EOS]

    def _batch(self, rows: Sequence[Sequence[int]]) -> list[bytes]:
        width = max(len(row) for row in rows)
        ids = np.full((len(rows), width), _PAD, dtype=np.int64)
        for number, row in enumerate(rows):
            ids[number, : len(row)] = row
        mask = (ids != _PAD).astype(np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self._inputs:
            feeds["token_type_ids"] = np.zeros_like(ids)
        states = np.asarray(self._session.run(None, feeds)[0], dtype=np.float32)
        if self.model.pooling == "cls":
            vectors = states[:, 0]
        else:
            weights = mask[:, :, None].astype(np.float32)
            vectors = (states * weights).sum(axis=1) / weights.sum(axis=1)
        vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
        return [vector.astype("<f4").tobytes() for vector in vectors]


def load(name: str, directory: Path | None) -> Encoder:
    if name == FAKE.name:
        return FakeEncoder()
    if directory is None:
        msg = "the model needs a directory"
        raise ValueError(msg)
    return OnnxEncoder(MODELS[name], directory)
