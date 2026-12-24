"""Benchmark for the lexical index (Phase 13 D2, ADR-029): SQLite FTS5 against Tantivy.

Both engines get the same analyzed terms (app.services.rag.analyzer), so only the engines are
compared: Recall@6 on the Persian and on all questions of the golden set, time to build, time
per question and memory. The memory of the FTS5 part at 500,000 items is the V13 value.
Tantivy is no dependency of the application: install it into a throwaway environment.

    PYTHONPATH=backend:tests/corpora python scripts/bench_lexical.py --engine fts5 --items 500000
"""

from __future__ import annotations

import argparse
import importlib
import resource
import statistics
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any, Final

from golden import golden, recall

from app.services.rag.analyzer import tokens
from app.services.rag.lexical import Entry, Kind, LexicalIndex, Query

OWNER: Final = uuid.UUID(int=1)
TOP: Final = 6
BATCH: Final = 2000
#: Words of one synthetic item: a long chat message, or a third of a document chunk.
WORDS: Final = 60
VOCABULARY: Final = 60_000

type Find = Callable[[str], list[str]]


def is_persian(text: str) -> bool:
    return any("\u0600" <= char <= "\u06ff" for char in text)


def resident_mb() -> float:
    with open("/proc/self/statm", encoding="ascii") as handle:
        return int(handle.read().split()[1]) * resource.getpagesize() / 1e6


def synthetic(count: int) -> Iterator[tuple[uuid.UUID, str]]:
    """Texts with a word frequency like that of a language (few common, many rare words)."""
    state = 1
    for number in range(count):
        words: list[str] = []
        for _ in range(WORDS):
            state = state * 6364136223846793005 + 1442695040888963407 & (1 << 64) - 1
            rank = int(VOCABULARY ** ((state >> 32) / 2**32))
            words.append(f"\u06a9{rank}" if rank % 2 else f"w{rank}")
        yield uuid.UUID(int=number + 1000), " ".join(words)


class Fts5:
    def __init__(self) -> None:
        self.index = LexicalIndex(8 << 30)

    def add(self, rows: list[tuple[uuid.UUID, str]]) -> None:
        self.index.add([Entry(Kind.CHUNK, key, OWNER, key, text) for key, text in rows])

    def finish(self) -> None:
        """Every batch is visible already."""

    def find(self, question: str) -> list[uuid.UUID]:
        return [hit.id for hit in self.index.search(Query(question, OWNER, [Kind.CHUNK], TOP))]

    def remove(self, key: uuid.UUID) -> None:
        self.index.remove(Kind.CHUNK, key)


class Tantivy:
    def __init__(self) -> None:
        self.api: Any = importlib.import_module("tantivy")
        builder = self.api.SchemaBuilder()
        builder.add_text_field("id", stored=True, tokenizer_name="raw")
        builder.add_text_field("body", stored=False, tokenizer_name="whitespace")
        # Without a path the index stays in memory.
        self.index = self.api.Index(builder.build())
        self.writer = self.index.writer(128_000_000, 1)

    def add(self, rows: list[tuple[uuid.UUID, str]]) -> None:
        for key, text in rows:
            document = self.api.Document(id=[str(key)], body=[" ".join(tokens(text))])
            self.writer.add_document(document)

    def finish(self) -> None:
        self.writer.commit()
        self.index.reload()

    def find(self, question: str) -> list[uuid.UUID]:
        words = " OR ".join(f'"{word}"' for word in dict.fromkeys(tokens(question)))
        if not words:
            return []
        searcher = self.index.searcher()
        hits = searcher.search(self.index.parse_query(words, ["body"]), TOP).hits
        return [uuid.UUID(searcher.doc(address)["id"][0]) for _, address in hits]

    def remove(self, key: uuid.UUID) -> None:
        self.writer.delete_documents("id", str(key))
        self.finish()


ENGINES: Final[dict[str, type[Fts5] | type[Tantivy]]] = {"fts5": Fts5, "tantivy": Tantivy}


def quality(name: str) -> None:
    notes, questions = golden()
    engine = ENGINES[name]()
    ids = {uuid.UUID(int=number + 1): note for number, note in enumerate(notes)}
    engine.add([(key, note.text) for key, note in ids.items()])
    engine.finish()
    for label, chosen in (
        ("Persian questions", [q for q in questions if is_persian(q.text)]),
        ("all questions", questions),
    ):
        found = [[ids[key].id for key in engine.find(question.text)] for question in chosen]
        value = recall(found, chosen)
        sys.stdout.write(f"{name}: Recall@{TOP} {label} ({len(chosen)}): {value:.3f}\n")


def capacity(name: str, count: int) -> None:
    before = resident_mb()
    engine = ENGINES[name]()
    started = time.perf_counter()
    rows: list[tuple[uuid.UUID, str]] = []
    for row in synthetic(count):
        rows.append(row)
        if len(rows) == BATCH:
            engine.add(rows)
            rows = []
    if rows:
        engine.add(rows)
    engine.finish()
    built = time.perf_counter() - started
    used = resident_mb() - before
    times: list[float] = []
    for number, (_, text) in enumerate(synthetic(200)):
        words = text.split()
        question = " ".join(words[number % 40 : number % 40 + 8])
        started = time.perf_counter()
        engine.find(question)
        times.append((time.perf_counter() - started) * 1000)
    started = time.perf_counter()
    engine.remove(uuid.UUID(int=1000))
    removed = (time.perf_counter() - started) * 1000
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1000
    own = f", index {engine.index.size_bytes / 1e6:.0f} MB" if isinstance(engine, Fts5) else ""
    sys.stdout.write(
        f"{name}: {count} items of {WORDS} words: built in {built:.0f} s, memory {used:.0f} MB"
        f"{own}, peak {peak:.0f} MB, question p50 {statistics.median(times):.1f} ms,"
        f" p95 {statistics.quantiles(times, n=20)[-1]:.1f} ms, removal {removed:.1f} ms\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=sorted(ENGINES), required=True)
    parser.add_argument("--items", type=int, default=0)
    args = parser.parse_args()
    quality(args.engine)
    if args.items:
        capacity(args.engine, args.items)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
