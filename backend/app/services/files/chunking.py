"""Chunkers of C8: prose, tables, code and logs. Pure functions over text.

Sizes are counted like everywhere else without a model tokenizer: three characters are one
token (app.services.chat.context).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Final

from tree_sitter import Language, Parser

CHARS_PER_TOKEN: Final = 3
MIN_CHARS: Final = 500 * CHARS_PER_TOKEN
MAX_CHARS: Final = 800 * CHARS_PER_TOKEN
OVERLAP_CHARS: Final = MAX_CHARS * 12 // 100
BLOCK_LINES: Final = 120
MAX_CHUNKS: Final = 20_000
_HEADING: Final = re.compile(r"#{1,6} \S")
_BLANK: Final = re.compile(r"\n[ \t]*\n")


class DocumentLimitError(Exception):
    """A document is over a limit of C8; it is refused as a whole."""


@dataclass(frozen=True)
class Chunk:
    text: str = field(repr=False)
    #: Position only (page, sheet, lines): this column is not encrypted.
    meta: dict[str, object] = field(default_factory=dict)


def _pieces(text: str, size: int) -> Iterator[str]:
    """Cut a paragraph that is too long, at a line, a sentence or a space."""
    while len(text) > size:
        window = text[:size]
        cut = max(window.rfind("\n"), window.rfind(". ") + 1, window.rfind("\u061f ") + 1)
        if cut < size // 2:
            cut = window.rfind(" ")
        if cut < size // 2:
            cut = size
        yield text[:cut].strip()
        text = text[cut:].strip()
    if text:
        yield text


def _tail(text: str) -> str:
    """The overlap: the end of a chunk, from a word boundary on."""
    tail = text[-OVERLAP_CHARS:]
    space = tail.find(" ")
    return tail[space + 1 :] if 0 <= space < len(tail) - 1 else tail


def chunk_prose(text: str, meta: dict[str, object] | None = None) -> list[Chunk]:
    """500 to 800 tokens, 12 % overlap, broken at headings and paragraphs."""
    where = meta or {}
    room = MAX_CHARS - OVERLAP_CHARS - 2
    blocks = [
        piece for block in _BLANK.split(text) if block.strip() for piece in _pieces(block, room)
    ]
    chunks: list[Chunk] = []
    current = ""
    for block in blocks:
        full = len(current) + len(block) + 2 > MAX_CHARS
        new_section = bool(_HEADING.match(block)) and len(current) >= MIN_CHARS
        if current and (full or new_section):
            chunks.append(Chunk(current, dict(where)))
            current = "" if new_section else _tail(current)
        current = f"{current}\n\n{block}" if current else block
    if current:
        chunks.append(Chunk(current, dict(where)))
    return chunks


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    return " ".join(text.split()).replace("|", "\\|")


def _row(cells: Sequence[object]) -> str:
    return "| " + " | ".join(_cell(cell) for cell in cells) + " |"


def chunk_table(
    rows: Iterator[Sequence[object]], meta: dict[str, object] | None = None
) -> list[Chunk]:
    """Markdown tables; every chunk repeats the header row."""
    where = meta or {}
    header = next(rows, None)
    if header is None:
        return []
    head = f"{_row(header)}\n|{' --- |' * len(header)}"
    chunks: list[Chunk] = []
    lines: list[str] = []
    first = number = 2
    size = len(head)

    def close(last: int) -> None:
        meta_rows = {**where, "rows": [first, last]}
        chunks.append(Chunk("\n".join([head, *lines]), meta_rows))

    for number, cells in enumerate(rows, start=2):
        line = _row(cells)[: MAX_CHARS * 2]
        if lines and size + len(line) > MAX_CHARS:
            close(number - 1)
            lines, first, size = [], number, len(head)
        lines.append(line)
        size += len(line) + 1
    close(number)
    return chunks


def chunk_lines(text: str, meta: dict[str, object] | None = None) -> list[Chunk]:
    """Blocks of 120 lines (logs, and code without a grammar)."""
    lines = text.splitlines()
    return _line_chunks(lines, range(BLOCK_LINES, len(lines), BLOCK_LINES), meta or {})


def _line_chunks(
    lines: Sequence[str], breaks: Sequence[int], where: dict[str, object]
) -> list[Chunk]:
    chunks: list[Chunk] = []
    start = 0
    for end in [*breaks, len(lines)]:
        block = "\n".join(lines[start:end])
        if block.strip():
            base = {**where, "lines": [start + 1, end]}
            # A single endless line must not become a single endless chunk.
            chunks += [
                Chunk(block[at : at + MAX_CHARS * 4], dict(base))
                for at in range(0, len(block), MAX_CHARS * 4)
            ]
        start = end
    return chunks


def chunk_code(text: str, language: Language, meta: dict[str, object] | None = None) -> list[Chunk]:
    """Break between the top-level nodes of the syntax tree, at most 120 lines per chunk."""
    lines = text.splitlines()
    tree = Parser(language).parse(text.encode("utf-8"))
    breaks: list[int] = []
    start = 0
    candidates = sorted({node.start_point[0] for node in tree.root_node.children})
    for row in [*candidates, len(lines)]:
        while row - start > BLOCK_LINES:
            before = [item for item in candidates if start < item <= start + BLOCK_LINES]
            start = max(before) if before else start + BLOCK_LINES
            breaks.append(start)
    return _line_chunks(lines, breaks, meta or {})


def checked(chunks: list[Chunk]) -> list[Chunk]:
    if len(chunks) > MAX_CHUNKS:
        raise DocumentLimitError
    return chunks
