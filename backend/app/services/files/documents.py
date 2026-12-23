"""Document parsers of C8. They run only inside the sandbox process.

Text is extracted; nothing in a document is executed or fetched. PDF files with JavaScript or
attachments and office files with macros are refused; external links are not followed and do
not appear in the text.
"""

from __future__ import annotations

import csv
import importlib
import io
import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

import docx
import tree_sitter_json
from docx.table import Table
from docx.text.paragraph import Paragraph
from PIL import Image
from tree_sitter import Language

from app.services.files.chunking import (
    Chunk,
    DocumentLimitError,
    checked,
    chunk_code,
    chunk_lines,
    chunk_prose,
    chunk_table,
)
from app.services.files.validate import DOCX_MIME, PDF_MIME, XLSX_MIME

# These two have no type stubs; what is used of them is typed below.
openpyxl = importlib.import_module("openpyxl")
pypdfium2 = importlib.import_module("pypdfium2")
pdfium = importlib.import_module("pypdfium2.raw")

MAX_PAGES: Final = 500
MAX_TEXT_CHARS: Final = 5_000_000
#: Scanned pages per job; the next job continues (C8).
OCR_PAGES_PER_JOB: Final = 100
#: A page with less text than this and at least one picture is a scan.
MIN_PAGE_TEXT: Final = 20
OCR_DPI: Final = 200
MAX_PAGE_PIXELS: Final = 4000


@dataclass
class Parsed:
    chunks: list[Chunk] = field(default_factory=list)
    chars: int = 0
    #: First scanned page that the next job has to read; None when the file is finished.
    next_page: int | None = None
    #: OCR readings by page number; the worker masks them before it cuts chunks.
    scans: dict[int, object] = field(default_factory=dict)

    def add(self, chunks: list[Chunk]) -> None:
        self.chunks += chunks
        self.chars += sum(len(chunk.text) for chunk in chunks)
        checked(self.chunks)
        if self.chars > MAX_TEXT_CHARS:
            raise DocumentLimitError


@dataclass(frozen=True)
class PageReader:
    """Reads one rendered page; when `keep_going` says False, the next job continues."""

    read: Callable[[Image.Image], object]
    keep_going: Callable[[], bool]


class _Bitmap(Protocol):
    def to_pil(self) -> Image.Image: ...


class _Page(Protocol):
    def get_size(self) -> tuple[float, float]: ...

    def get_objects(self, filter: Sequence[int]) -> Iterable[object]: ...

    def render(self, *, scale: float, may_draw_forms: bool) -> _Bitmap: ...


class ActiveContentError(Exception):
    """The document carries JavaScript, attachments or macros."""


def parse(content: bytes, mime: str, suffix: str, first_page: int, reader: PageReader) -> Parsed:
    if mime == PDF_MIME:
        return parse_pdf(content, first_page, reader)
    parsed = Parsed()
    if mime == DOCX_MIME:
        _docx(content, parsed)
    elif mime == XLSX_MIME:
        _xlsx(content, parsed)
    else:
        _text(_decoded(content), mime, suffix, parsed)
    return parsed


# -- text ----------------------------------------------------------------------


def _decoded(content: bytes) -> str:
    if len(content) > MAX_TEXT_CHARS * 4:
        raise DocumentLimitError
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text
    return content.decode("cp1256", "replace").replace("\x00", "")


def _text(text: str, mime: str, suffix: str, parsed: Parsed) -> None:
    if len(text) > MAX_TEXT_CHARS:
        raise DocumentLimitError
    if suffix == ".csv" or mime in ("text/csv", "application/csv"):
        parsed.add(chunk_table(_csv_rows(text)))
    elif mime == "application/json" or suffix == ".json":
        parsed.add(chunk_code(_readable_json(text), Language(tree_sitter_json.language())))
    elif suffix == ".log" or mime == "application/x-ndjson":
        parsed.add(chunk_lines(text))
    else:
        parsed.add(chunk_prose(text))


def _csv_rows(text: str) -> Iterator[Sequence[object]]:
    try:
        dialect: type[csv.Dialect] = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return iter(csv.reader(io.StringIO(text), dialect))


def _readable_json(text: str) -> str:
    """One value per line, so that a minified file has boundaries to break at."""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=1)
    except (ValueError, RecursionError):
        return text


# -- office --------------------------------------------------------------------


def _docx(content: bytes, parsed: Parsed) -> None:
    document = docx.Document(io.BytesIO(content))
    prose: list[str] = []

    def flush() -> None:
        if prose:
            parsed.add(chunk_prose("\n\n".join(prose)))
            prose.clear()

    for block in document.iter_inner_content():
        if isinstance(block, Table):
            flush()
            parsed.add(chunk_table(iter([[cell.text for cell in row.cells] for row in block.rows])))
        elif isinstance(block, Paragraph) and block.text.strip():
            style = (block.style.name if block.style is not None else None) or ""
            level = style.removeprefix("Heading ")
            heading = style.startswith("Heading ") and level.isdigit()
            prose.append(f"{'#' * min(int(level), 6)} {block.text}" if heading else block.text)
    flush()


def _xlsx(content: bytes, parsed: Parsed) -> None:
    """One table per sheet; a formula is stored as its value and its text."""
    values = openpyxl.load_workbook(io.BytesIO(content), True, data_only=True, keep_links=False)
    formulas = openpyxl.load_workbook(io.BytesIO(content), True, data_only=False, keep_links=False)
    for number, name in enumerate(values.sheetnames, start=1):
        shown = values[name].iter_rows(values_only=True)
        written = formulas[name].iter_rows(values_only=True)
        rows = (
            [_formula(value, source) for value, source in zip(left, right, strict=False)]
            for left, right in zip(shown, written, strict=False)
        )
        parsed.add(chunk_table(iter(_bounded(rows)), {"sheet": number}))


def _formula(value: object, source: object) -> object:
    if isinstance(source, str) and source.startswith("="):
        # An external reference names a file of the owner's machine: only the value stays.
        shown = "" if value is None else value
        return shown if "[" in source else f"{shown} ({source})"
    return value


def _bounded(rows: Iterator[Sequence[object]]) -> Iterator[Sequence[object]]:
    """Stop an endless sheet while it is read, not after it is in memory."""
    chars = 0
    for row in rows:
        if any(cell is not None for cell in row):
            chars += sum(len(str(cell)) for cell in row if cell is not None)
            if chars > MAX_TEXT_CHARS:
                raise DocumentLimitError
            yield row


# -- PDF -----------------------------------------------------------------------


def parse_pdf(content: bytes, first_page: int, reader: PageReader) -> Parsed:
    """Text pages in the first job; scanned pages in portions, continued by later jobs."""
    parsed = Parsed()
    pdf = pypdfium2.PdfDocument(content)
    try:
        if len(pdf) > MAX_PAGES:
            raise DocumentLimitError
        if pdfium.FPDFDoc_GetJavaScriptActionCount(pdf) or pdfium.FPDFDoc_GetAttachmentCount(pdf):
            raise ActiveContentError
        for index in range(first_page, len(pdf)):
            page = pdf[index]
            text = page.get_textpage().get_text_bounded()
            if len(text.strip()) >= MIN_PAGE_TEXT or not _has_picture(page):
                parsed.add(chunk_prose(text, {"page": index + 1}))
            elif len(parsed.scans) >= OCR_PAGES_PER_JOB or not reader.keep_going():
                parsed.next_page = index
                break
            else:
                parsed.scans[index + 1] = reader.read(_rendered(page))
            page.close()
    finally:
        pdf.close()
    return parsed


def _has_picture(page: _Page) -> bool:
    return next(iter(page.get_objects(filter=(pdfium.FPDF_PAGEOBJ_IMAGE,))), None) is not None


def _rendered(page: _Page) -> Image.Image:
    """A page of an absurd size is rendered smaller instead of filling the memory."""
    longest = max(page.get_size()) or 1.0
    scale = min(OCR_DPI / 72, MAX_PAGE_PIXELS / longest)
    return page.render(scale=scale, may_draw_forms=False).to_pil().convert("RGB")
