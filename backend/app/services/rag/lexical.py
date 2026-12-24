"""In-memory full text index (C9 D2): SQLite FTS5 with BM25, never on disk.

The database lives in the memory of the process and dies with it. Only terms and ids are in it;
a hit is an id, and its text is read and decrypted from PostgreSQL. The size has a hard limit:
SQLite refuses to grow over it, and the owner of the index then keeps the titles only (C9).

Calls block, so the service runs them in a thread; the lock keeps them one after the other.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Final

from app.services.rag.analyzer import tokens

PAGE_BYTES: Final = 4096
#: Terms of one question; the rest of a long text adds time, not precision.
MAX_QUERY_TERMS: Final = 64
_SCHEMA: Final = """
CREATE TABLE owners (n INTEGER PRIMARY KEY, id BLOB NOT NULL UNIQUE);
CREATE TABLE groups (n INTEGER PRIMARY KEY, id BLOB NOT NULL UNIQUE);
CREATE TABLE items (
    n INTEGER PRIMARY KEY, id BLOB NOT NULL, kind INTEGER NOT NULL,
    owner INTEGER NOT NULL, grp INTEGER NOT NULL);
CREATE UNIQUE INDEX items_id ON items (id, kind);
CREATE INDEX items_group ON items (grp);
CREATE VIRTUAL TABLE terms USING fts5(
    body, content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 0');
"""
_REMOVE_ITEM: Final = (
    "DELETE FROM terms WHERE rowid IN (SELECT n FROM items WHERE id = ? AND kind = ?)",
    "DELETE FROM items WHERE id = ? AND kind = ?",
)
_REMOVE_GROUP: Final = (
    "DELETE FROM terms WHERE rowid IN"
    " (SELECT n FROM items WHERE grp = (SELECT n FROM groups WHERE id = ?))",
    "DELETE FROM items WHERE grp = (SELECT n FROM groups WHERE id = ?)",
    "DELETE FROM groups WHERE id = ?",
)
#: Four places for the kinds; places that are not needed hold 0, which is no kind.
_SEARCH: Final = (
    "SELECT items.kind, items.id, groups.id, -bm25(terms) AS score"
    " FROM terms JOIN items ON items.n = terms.rowid JOIN groups ON groups.n = items.grp"
    " WHERE terms MATCH ? AND items.owner = (SELECT n FROM owners WHERE id = ?)"
    " AND items.kind IN (?, ?, ?, ?)"
    " AND (? OR items.kind = ? OR items.grp IN (SELECT n FROM temp.scope))"
    " ORDER BY score DESC, items.n LIMIT ?"
)


class Kind(IntEnum):
    TITLE = 1
    MESSAGE = 2
    MEMORY = 3
    CHUNK = 4


class IndexFullError(Exception):
    """The next entry would exceed the memory limit; nothing of this batch was stored."""


@dataclass(frozen=True)
class Entry:
    kind: Kind
    id: uuid.UUID
    owner: uuid.UUID
    #: The conversation or document it belongs to (a memory item: itself).
    group: uuid.UUID
    text: str = field(repr=False)


@dataclass(frozen=True)
class Query:
    """`every_word`: all words must be there and the last one may be unfinished (search box);
    otherwise any word counts (retrieval). `groups` limits the hits to these conversations or
    documents; memory items are in every scope.
    """

    text: str = field(repr=False)
    owner: uuid.UUID
    kinds: Collection[Kind]
    limit: int
    groups: Collection[uuid.UUID] | None = None
    every_word: bool = False


@dataclass(frozen=True)
class Hit:
    kind: Kind
    id: uuid.UUID
    group: uuid.UUID
    #: Higher is better.
    score: float


class LexicalIndex:
    def __init__(self, max_bytes: int) -> None:
        self._max_pages = max(max_bytes // PAGE_BYTES, 64)
        self._lock = threading.Lock()
        self._db = self._open()

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        # Nothing may reach a disk, not even a temporary sort.
        db.execute("PRAGMA temp_store = MEMORY")
        db.execute(f"PRAGMA page_size = {PAGE_BYTES:d}")
        db.execute(f"PRAGMA max_page_count = {self._max_pages:d}")
        db.executescript(_SCHEMA)
        db.execute("CREATE TEMP TABLE scope (n INTEGER PRIMARY KEY)")
        return db

    # -- writing ---------------------------------------------------------------

    def add(self, entries: Iterable[Entry]) -> None:
        """Insert or replace a batch, together or not at all."""
        analyzed = [(entry, " ".join(tokens(entry.text))) for entry in entries]
        with self._lock:
            self._db.execute("BEGIN")
            try:
                for entry, body in analyzed:
                    self._run(_REMOVE_ITEM, (entry.id.bytes, entry.kind.value))
                    row = self._db.execute(
                        "INSERT INTO items (id, kind, owner, grp) VALUES (?, ?, ?, ?)",
                        (
                            entry.id.bytes,
                            entry.kind.value,
                            self._number("owners", entry.owner),
                            self._number("groups", entry.group),
                        ),
                    )
                    self._db.execute(
                        "INSERT INTO terms (rowid, body) VALUES (?, ?)", (row.lastrowid, body)
                    )
                self._db.execute("COMMIT")
            except sqlite3.OperationalError:
                # The memory limit is the only thing that can refuse a write here.
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise IndexFullError from None

    def _number(self, table: str, value: uuid.UUID) -> int:
        """A small number for an id that many rows share."""
        find, insert = {
            "owners": ("SELECT n FROM owners WHERE id = ?", "INSERT INTO owners (id) VALUES (?)"),
            "groups": ("SELECT n FROM groups WHERE id = ?", "INSERT INTO groups (id) VALUES (?)"),
        }[table]
        known = self._db.execute(find, (value.bytes,)).fetchone()
        if known is not None:
            return int(known[0])
        return int(self._db.execute(insert, (value.bytes,)).lastrowid or 0)

    def _run(self, statements: Sequence[str], values: tuple[object, ...]) -> None:
        for statement in statements:
            self._db.execute(statement, values)

    def remove(self, kind: Kind, item_id: uuid.UUID) -> None:
        with self._lock:
            self._run(_REMOVE_ITEM, (item_id.bytes, kind.value))

    def remove_group(self, group: uuid.UUID) -> None:
        """A conversation or document with everything in it."""
        with self._lock:
            self._run(_REMOVE_GROUP, (group.bytes,))

    def clear(self) -> None:
        with self._lock:
            self._db.close()
            self._db = self._open()

    # -- reading ---------------------------------------------------------------

    def search(self, query: Query) -> list[Hit]:
        """The best entries by BM25."""
        words = list(dict.fromkeys(tokens(query.text)))[:MAX_QUERY_TERMS]
        if not words or not query.kinds or query.limit < 1:
            return []
        quoted = [f'"{word}"' for word in words]
        if query.every_word:
            quoted[-1] += "*"
        match = (" AND " if query.every_word else " OR ").join(quoted)
        kinds = [kind.value if kind in query.kinds else 0 for kind in Kind]
        everywhere = query.groups is None
        with self._lock:
            self._db.execute("DELETE FROM temp.scope")
            self._db.executemany(
                "INSERT OR IGNORE INTO temp.scope SELECT n FROM groups WHERE id = ?",
                [(group.bytes,) for group in query.groups or ()],
            )
            rows: list[tuple[int, bytes, bytes, float]] = self._db.execute(
                _SEARCH,
                [match, query.owner.bytes, *kinds, everywhere, Kind.MEMORY.value, query.limit],
            ).fetchall()
        return [
            Hit(Kind(kind), uuid.UUID(bytes=item), uuid.UUID(bytes=group), float(score))
            for kind, item, group, score in rows
        ]

    def groups(self) -> set[uuid.UUID]:
        """Every conversation and document that has entries."""
        with self._lock:
            rows = self._db.execute("SELECT id FROM groups").fetchall()
        return {uuid.UUID(bytes=row[0]) for row in rows}

    def __len__(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT count(*) FROM items").fetchone()[0])

    @property
    def size_bytes(self) -> int:
        with self._lock:
            pages = int(self._db.execute("PRAGMA page_count").fetchone()[0])
        return pages * PAGE_BYTES
