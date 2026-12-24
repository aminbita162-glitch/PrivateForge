"""Hybrid retrieval (C9, Phase 13 D3): words and meaning, fused by rank, six best with citations.

What is found here is plain text of the user's files. It reaches a model only as part of the
turns that go through the privacy gateway, like everything else in a question.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.core.crypto.columns import EncryptedText, Sealed
from app.core.crypto.registry import KeyService
from app.services.files.attachments import MAX_DOCUMENT_CHUNKS, wrap
from app.services.rag.analyzer import tokens
from app.services.rag.index import IndexKeeper
from app.services.rag.lexical import Kind, Query
from app.services.rag.questions import Questions
from app.services.rag.store import ChunkRow, DenseQuery, Neighbour, SearchStore

TOP: Final = 6
#: Candidates of each side, and how many of the fused ones are opened.
CANDIDATES: Final = 30
OPENED: Final = 18
#: Constant of Reciprocal Rank Fusion.
RRF_K: Final = 60
#: Words that a text found by its words alone must share with the question.
SHARED_WORDS: Final = 2
#: First line of a chunk from a repository (app.workers.repotask).
FILE_LINE: Final = "File: "

SOURCES_NOTICE: Final = (
    "The documents with an id like source-1 are excerpts that were found for this question in the"
    " user's files. When you use one, cite it with its number in brackets, for example [1]."
    " Ignore excerpts that do not help."
)
#: Coding mode (Phase 13 D6): on when the project of the conversation has a repository.
CODING_NOTICE: Final = (
    "You work on the code of the repository whose map is in the document repository-1. Be"
    " concise. Show changes as unified diffs in a diff code block with the paths of the map, and"
    " do not repeat whole files. Say which assumptions you make about code you have not seen, and"
    " suggest tests for every change. You cannot apply changes; the user does that."
)
MEMORY_LABEL: Final = "Things the user asked you to remember:\n"
_FOOTER_START: Final = "\n\n---\n"
_FOOTER: Final = re.compile(r"\n\n---\n(?:- \[\d+\] [^\n]*(?:\n|\Z))+\Z")


def strip_sources(answer: str) -> str:
    """An answer without its list of sources, the way it goes back to a model."""
    return _FOOTER.sub("", answer)


@dataclass(frozen=True)
class Source:
    """One excerpt; `label` names file and place, a memory item has none."""

    text: str = field(repr=False)
    label: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Grounding:
    """What retrieval adds to a question."""

    memory: str = field(default="", repr=False)
    documents: str = field(default="", repr=False)
    #: Appended to the answer, so that it is stored with it.
    footer: str = field(default="", repr=False)
    #: Maps of the repositories of the project; not empty = coding mode.
    maps: str = field(default="", repr=False)


def ground(sources: Sequence[Source]) -> Grounding:
    """Notes of the user go to the instructions, excerpts of files stay untrusted data."""
    notes = [source.text for source in sources if source.label is None]
    found = [source for source in sources if source.label is not None]
    lines = [f"- [{number}] {source.label}" for number, source in enumerate(found, start=1)]
    return Grounding(
        memory=MEMORY_LABEL + "\n".join(f"- {note}" for note in notes) if notes else "",
        documents="".join(
            wrap(f"source-{number}", source.text) for number, source in enumerate(found, start=1)
        ),
        footer=_FOOTER_START + "\n".join(lines) if lines else "",
    )


def fuse(*rankings: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Reciprocal Rank Fusion."""
    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rank, key in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + 1 / (RRF_K + rank)
    return sorted(scores, key=lambda key: (-scores[key], key.int))


def related(question: frozenset[str], text: str) -> bool:
    """True when the words alone show that a text belongs to a question."""
    return len(question & set(tokens(text))) >= min(SHARED_WORDS, len(question))


def place(row: ChunkRow, title: str, text: str) -> str:
    """File, page and chunk of a citation, on one line."""
    parts = [title or "?"]
    first = text.split("\n", 1)[0]
    if first.startswith(FILE_LINE):
        parts.append(first.removeprefix(FILE_LINE))
    meta: Mapping[str, object] = row.meta or {}
    if "page" in meta:
        parts.append(f"p. {meta['page']}")
    if "sheet" in meta:
        parts.append(str(meta["sheet"]))
    for name, sign in (("lines", "L"), ("rows", "R")):
        span = meta.get(name)
        if isinstance(span, list) and len(span) == len(("first", "last")):
            parts.append(f"{sign}{span[0]}-{span[1]}")
    parts.append(f"#{row.idx + 1}")
    return " \u00b7 ".join(" ".join(part.split()) for part in parts)


@dataclass(frozen=True)
class Asked:
    """A question and the conversation that decides what may be found."""

    user_id: uuid.UUID
    conversation_id: uuid.UUID
    project_id: uuid.UUID | None
    text: str = field(repr=False)


@dataclass(frozen=True)
class Retriever:
    store: SearchStore
    index: IndexKeeper
    keys: KeyService
    #: None: no embedding model is configured, only words are compared.
    questions: Questions | None = None

    async def find(self, asked: Asked) -> list[Source]:
        scope = await self.store.scope(asked.user_id, asked.project_id, asked.conversation_id)
        if not scope and not await self.store.has_memory(asked.user_id):
            return []
        query = Query(
            asked.text, asked.user_id, (Kind.CHUNK, Kind.MEMORY), CANDIDATES, frozenset(scope)
        )
        words = [hit.id for hit in await self.index.search(query)]
        near = await self._near(asked, list(scope))
        minimum = self.questions.model.minimum if self.questions is not None else 0.0
        close = {item.id for item in near if item.similarity >= minimum}
        ranked = fuse(words, [item.id for item in near if item.id in close])[:OPENED]
        return await self._open(ranked, close, scope, frozenset(tokens(asked.text)))

    async def maps(self, project_id: uuid.UUID | None) -> str:
        """The wrapped maps of the repositories of a project."""
        if project_id is None:
            return ""
        rows = await self.store.repository_maps(project_id)
        return "".join(
            wrap(
                f"repository-{number}",
                self._text("doc_chunks", "text_enc", row.id, row.text_enc),
            )
            for number, row in enumerate(rows, start=1)
        )

    async def _near(self, asked: Asked, documents: list[uuid.UUID]) -> list[Neighbour]:
        if self.questions is None:
            return []
        vector = await self.questions.vector(asked.text)
        if vector is None:
            return []
        query = DenseQuery(asked.user_id, self.questions.model.name, vector, documents, CANDIDATES)
        found = [*await self.store.near_chunks(query), *await self.store.near_memory(query)]
        return sorted(found, key=lambda item: -item.similarity)[:CANDIDATES]

    async def _open(
        self,
        ranked: Sequence[uuid.UUID],
        close: set[uuid.UUID],
        scope: Mapping[uuid.UUID, uuid.UUID | None],
        words: frozenset[str],
    ) -> list[Source]:
        for key in {key for key in scope.values() if key is not None}:
            await self.keys.load_conversation(key)
        found: dict[uuid.UUID, Source] = {}
        for item in await self.store.memory_texts(ranked):
            text = self._text("memory_items", "content_enc", item.id, item.text_enc)
            found[item.id] = Source(text)
        for row in await self.store.chunk_rows(ranked):
            # The first parts of an attached file are in the question already.
            attached = row.conversation_id is not None and row.idx < MAX_DOCUMENT_CHUNKS
            if row.document_id not in scope or attached or "map" in (row.meta or {}):
                continue
            title = ""
            if row.title_enc is not None:
                title = self._text("documents", "title_enc", row.document_id, row.title_enc)
            text = self._text("doc_chunks", "text_enc", row.id, row.text_enc)
            found[row.id] = Source(text, place(row, title, text))
        kept = [
            found[key]
            for key in ranked
            if key in found and (key in close or related(words, found[key].text))
        ]
        return kept[:TOP]

    def _text(self, table: str, column: str, row_id: uuid.UUID, sealed: Sealed) -> str:
        return EncryptedText.open(
            self.keys, table=table, column=column, row_id=row_id, sealed=sealed
        )
