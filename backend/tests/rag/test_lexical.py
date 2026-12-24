"""In-memory index (C9, D2): ranking, scopes, removal and the memory limit."""

from __future__ import annotations

import uuid
from collections.abc import Collection

import pytest

from app.services.rag.lexical import Entry, IndexFullError, Kind, LexicalIndex, Query

ME, OTHER = uuid.UUID(int=1), uuid.UUID(int=2)
CHAT, DOCUMENT = uuid.UUID(int=10), uuid.UUID(int=11)
ALL = tuple(Kind)


def entry(
    number: int, text: str, kind: Kind = Kind.CHUNK, *, owner: uuid.UUID = ME, group: int = 11
) -> Entry:
    return Entry(kind, uuid.UUID(int=number), owner, uuid.UUID(int=group), text)


@pytest.fixture
def index() -> LexicalIndex:
    found = LexicalIndex(16 << 20)
    found.add(
        [
            entry(100, "the boiler valve in the cellar"),
            entry(101, "a valve"),
            entry(102, "the boiler of the greenhouse and its boiler pump", Kind.MESSAGE, group=10),
            entry(103, "boiler", Kind.TITLE, group=10),
            entry(104, "my boiler is old", Kind.MEMORY, group=104),
            entry(105, "boiler of somebody else", owner=OTHER),
        ]
    )
    return found


def ids(
    index: LexicalIndex,
    question: str,
    kinds: Collection[Kind] = ALL,
    groups: Collection[uuid.UUID] | None = None,
    *,
    every_word: bool = False,
) -> list[int]:
    query = Query(question, ME, kinds, 10, groups, every_word)
    return [hit.id.int for hit in index.search(query)]


def test_more_matching_words_rank_higher_and_owners_are_separate(index: LexicalIndex) -> None:
    assert set(ids(index, "boiler valve")[:2]) == {100, 101}
    assert ids(index, "boiler valve cellar")[0] == 100
    assert 105 not in ids(index, "boiler")
    assert ids(index, "what is the") == []
    assert ids(index, "missing") == []


def test_scopes(index: LexicalIndex) -> None:
    assert ids(index, "boiler", kinds=(Kind.TITLE,)) == [103]
    assert ids(index, "boiler", kinds=()) == []
    # Memory items are in every scope, documents only in theirs.
    assert set(ids(index, "boiler", groups=[DOCUMENT])) == {100, 104}
    assert set(ids(index, "boiler", groups=[])) == {104}
    assert index.search(Query("boiler", ME, ALL, 0)) == []


def test_the_search_box_needs_every_word_and_completes_the_last(index: LexicalIndex) -> None:
    assert ids(index, "boiler green", every_word=True) == [102]
    assert ids(index, "green boiler valve", every_word=True) == []


def test_a_question_is_never_query_syntax(index: LexicalIndex) -> None:
    for hostile in (
        '"',
        'boiler" OR "x',
        "NEAR(boiler valve)",
        "body: boiler",
        "boiler*",
        "-",
        "()",
    ):
        assert 105 not in ids(index, hostile)


def test_removed_entries_are_gone_at_once(index: LexicalIndex) -> None:
    index.remove(Kind.CHUNK, uuid.UUID(int=100))
    assert 100 not in ids(index, "boiler valve cellar")
    index.remove_group(CHAT)
    assert ids(index, "boiler") == [104]
    assert index.groups() == {DOCUMENT, uuid.UUID(int=104)}
    index.remove_group(uuid.UUID(int=999))
    assert len(index) == 3
    index.clear()
    assert (len(index), ids(index, "boiler")) == (0, [])


def test_adding_again_replaces(index: LexicalIndex) -> None:
    index.add([entry(101, "a tap")])
    assert ids(index, "valve") == [100]
    assert ids(index, "tap") == [101]


def test_the_memory_limit_is_hard_and_a_refused_batch_leaves_nothing() -> None:
    limit = 1 << 20
    index = LexicalIndex(limit)
    index.add([entry(1, "first")])
    batch = [entry(n, " ".join(f"w{n * k}" for k in range(1, 60))) for n in range(2, 5000)]
    with pytest.raises(IndexFullError):
        index.add(batch)
    assert index.size_bytes <= limit
    assert len(index) == 1
    assert ids(index, "first") == [1]
