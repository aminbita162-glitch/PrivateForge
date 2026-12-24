"""Benchmark of the embedding runtimes (Phase 13 D1, ADR-030).

One process measures one runtime with one model, so the memory belongs to it alone. The texts
are the golden set (tests/corpora) and synthetic chunks of the size that documents have. Dense
search only: what the lexical index adds is measured by scripts/rag_eval.sh.

    python scripts/bench_embeddings.py --runtime onnx --model bge-m3-int8 --files DIR
    python scripts/bench_embeddings.py --runtime sentence-transformers --model BAAI/bge-m3
    python scripts/bench_embeddings.py --runtime ollama --model bge-m3 --url http://127.0.0.1:11434
"""

from __future__ import annotations

import argparse
import importlib
import json
import platform
import resource
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from http.client import HTTPConnection
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import numpy as np
import numpy.typing as npt
from golden import golden, recall

TOP: Final = 6
CHUNKS: Final = 24
TIMEOUT_S: Final = 600.0

type Vectors = npt.NDArray[np.float32]
type Encode = Callable[[Sequence[str], bool], Vectors]


def onnx(args: argparse.Namespace) -> Encode:
    encoder = importlib.import_module("app.workers.encoder").load(args.model, args.files)

    def encode(texts: Sequence[str], question: bool) -> Vectors:
        packed = b"".join(encoder.encode(texts, question=question))
        return np.frombuffer(packed, dtype="<f4").reshape(len(texts), -1)

    return encode


def sentence_transformers(args: argparse.Namespace) -> Encode:
    importlib.import_module("torch").set_num_threads(1)
    library = importlib.import_module("sentence_transformers")
    model = library.SentenceTransformer(args.model, device="cpu", revision=args.revision)
    e5 = "e5" in args.model

    def encode(texts: Sequence[str], question: bool) -> Vectors:
        prefix = ("query: " if question else "passage: ") if e5 else ""
        found = model.encode(
            [prefix + text for text in texts], batch_size=4, normalize_embeddings=True
        )
        return np.asarray(found, dtype=np.float32)

    return encode


def ollama(args: argparse.Namespace) -> Encode:
    address = urlsplit(args.url)

    def encode(texts: Sequence[str], _question: bool) -> Vectors:
        connection = HTTPConnection(address.hostname or "", address.port, timeout=TIMEOUT_S)
        body = json.dumps({"model": args.model, "input": list(texts), "options": {"num_thread": 1}})
        connection.request("POST", "/api/embed", body)
        found = np.asarray(json.loads(connection.getresponse().read())["embeddings"], np.float32)
        return np.asarray(found / np.linalg.norm(found, axis=1, keepdims=True), np.float32)

    return encode


RUNTIMES: Final[dict[str, Callable[[argparse.Namespace], Encode]]] = {
    "onnx": onnx,
    "sentence-transformers": sentence_transformers,
    "ollama": ollama,
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", choices=sorted(RUNTIMES), required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--revision")
    parser.add_argument("--files", type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:11434")
    args = parser.parse_args()
    started = time.perf_counter()
    encode = RUNTIMES[args.runtime](args)
    encode(["warm up"], True)
    loaded = time.perf_counter() - started
    notes, questions = golden()
    passages = encode([note.text for note in notes], False)
    times: list[float] = []
    ranks: list[int] = []
    found: list[list[str]] = []
    best: list[float] = []
    for question in questions:
        started = time.perf_counter()
        vector = encode([question.text], True)[0]
        times.append((time.perf_counter() - started) * 1000)
        scores = passages @ vector
        order = [notes[at].id for at in np.argsort(-scores)]
        ranks.append(order.index(question.note) + 1)
        found.append(order[:TOP])
        best.append(float(scores[[note.id for note in notes].index(question.note)]))
    chunks = [" ".join(note.text for note in notes[at : at + 12]) for at in range(CHUNKS)]
    started = time.perf_counter()
    encode(chunks, False)
    speed = CHUNKS / (time.perf_counter() - started)
    unrelated = np.sort(passages[:60] @ passages[60:].T, axis=None)
    result = {
        "runtime": args.runtime,
        "model": args.model,
        "arch": platform.machine(),
        "recall_at_6": round(recall(found, questions), 3),
        "recall_at_1": round(sum(rank == 1 for rank in ranks) / len(ranks), 3),
        "mrr": round(statistics.fmean(1 / rank for rank in ranks), 3),
        "worst_rank": max(ranks),
        "chunks_per_s": round(speed, 2),
        "question_ms": round(statistics.median(times), 1),
        "load_s": round(loaded, 1),
        "peak_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1000),
        "answer_similarity_min": round(min(best), 3),
        "answer_similarity_median": round(statistics.median(best), 3),
        "note_similarity_median": round(float(np.median(unrelated)), 3),
        "dimension": int(passages.shape[1]),
    }
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
