"""D6, D10: hostile documents are refused, harmless ones become text and nothing else."""

from __future__ import annotations

import contextlib
import importlib
import io
import zipfile
from collections.abc import Iterator

import docx
import pytest
from PIL import Image

from app.core.errors import ApiError
from app.services.files import documents, validate
from app.services.files.chunking import DocumentLimitError
from app.services.files.documents import ActiveContentError, PageReader, Parsed, parse
from app.services.files.validate import DOCX_MIME, PDF_MIME, XLSX_MIME

# Neither has type stubs.
openpyxl = importlib.import_module("openpyxl")
pypdfium2 = importlib.import_module("pypdfium2")

READER = PageReader(lambda _: [], lambda: True)


def text_of(parsed: Parsed) -> str:
    return "\n".join(chunk.text for chunk in parsed.chunks)


def docx_bytes(*paragraphs: str) -> bytes:
    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def rebuilt(content: bytes, changes: dict[str, bytes]) -> bytes:
    """The same container with parts replaced or added."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as old, zipfile.ZipFile(buffer, "w") as new:
        for name in old.namelist():
            new.writestr(name, changes.pop(name) if name in changes else old.read(name))
        for name, data in changes.items():
            new.writestr(name, data)
    return buffer.getvalue()


def part(content: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return archive.read(name)


def pdf_objects(*objects: bytes) -> bytes:
    """A PDF from its objects; the first one is the catalog."""
    out, offsets = b"%PDF-1.7\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%b\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    size = len(objects) + 1
    return out + (
        b"xref\n0 %d\n0000000000 65535 f \n%btrailer\n<< /Size %d /Root 1 0 R >>\n"
        b"startxref\n%d\n%%%%EOF\n" % (size, table, size, len(out))
    )


PAGES = b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"
PAGE = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>"


def blank_pdf(pages: int) -> bytes:
    pdf = pypdfium2.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(100, 100)
    buffer = io.BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


def scanned_pdf(pages: int) -> bytes:
    picture = Image.new("RGB", (40, 40), (10, 120, 200))
    buffer = io.BytesIO()
    more = [picture.copy() for _ in range(pages - 1)]
    picture.save(buffer, format="PDF", save_all=True, append_images=more)
    return buffer.getvalue()


# -- office ------------------------------------------------------------------------


def test_docx_text_headings_and_tables() -> None:
    document = docx.Document()
    document.add_heading("Report", level=1)
    document.add_paragraph("First paragraph.")
    table = document.add_table(rows=2, cols=2)
    for cell, value in zip(table.rows[0].cells, ("name", "sum"), strict=True):
        cell.text = value
    for cell, value in zip(table.rows[1].cells, ("rent", "900"), strict=True):
        cell.text = value
    buffer = io.BytesIO()
    document.save(buffer)
    text = text_of(parse(buffer.getvalue(), DOCX_MIME, ".docx", 0, READER))
    assert "# Report" in text
    assert "First paragraph." in text
    assert "rent" in text


def test_xml_entities_of_a_docx_are_not_resolved(tmp_path_factory: pytest.TempPathFactory) -> None:
    secret = tmp_path_factory.mktemp("host") / "secret.txt"
    secret.write_text("CONTENT-OF-A-HOST-FILE")
    content = docx_bytes("MARK")
    xml = part(content, "word/document.xml")
    start = xml.index(b"<w:document")
    doctype = f'<!DOCTYPE r [<!ENTITY x SYSTEM "file://{secret}">]>'.encode()
    evil = rebuilt(
        content,
        {"word/document.xml": xml[:start] + doctype + xml[start:].replace(b"MARK", b"A&x;B")},
    )
    assert "HOST-FILE" not in text_of(parse(evil, DOCX_MIME, ".docx", 0, READER))


def test_entity_expansion_does_not_fill_the_memory() -> None:
    content = docx_bytes("MARK")
    xml = part(content, "word/document.xml")
    start = xml.index(b"<w:document")
    levels = "".join(f'<!ENTITY e{number} "{f"&e{number - 1};" * 10}">' for number in range(1, 10))
    doctype = f'<!DOCTYPE r [<!ENTITY e0 "lol">{levels}]>'.encode()
    evil = rebuilt(
        content,
        {"word/document.xml": xml[:start] + doctype + xml[start:].replace(b"MARK", b"&e9;")},
    )
    # A refusal by the XML parser is as good as a short text.
    with contextlib.suppress(ValueError, SyntaxError):
        assert len(text_of(parse(evil, DOCX_MIME, ".docx", 0, READER))) < 1000


def test_a_file_with_macros_is_refused() -> None:
    evil = rebuilt(docx_bytes("hello"), {"word/vbaProject.bin": b"macro"})
    with pytest.raises(ApiError) as caught:
        validate.check_upload(evil, detect=lambda _: DOCX_MIME)
    assert (caught.value.status_code, caught.value.code) == (422, "ACTIVE_CONTENT")


def test_xlsx_keeps_values_and_formulas_and_drops_external_links() -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["item", "amount", "source"])
    sheet.append(["rent", 900, "='file:///C:/Users/me/[private.xlsx]Sheet1'!A1"])
    sheet.append(["total", "=SUM(B2:B2)", None])
    buffer = io.BytesIO()
    book.save(buffer)
    text = text_of(parse(buffer.getvalue(), XLSX_MIME, ".xlsx", 0, READER))
    assert "rent" in text
    assert "=SUM(B2:B2)" in text
    assert "private.xlsx" not in text


# -- PDF ---------------------------------------------------------------------------


def test_a_pdf_with_javascript_is_refused() -> None:
    names = b"<< /JavaScript << /Names [(a) << /S /JavaScript /JS (app.alert\\(1\\)) >>] >> >>"
    catalog = b"<< /Type /Catalog /Pages 2 0 R /Names %b >>" % names
    with pytest.raises(ActiveContentError):
        parse(pdf_objects(catalog, PAGES, PAGE), PDF_MIME, ".pdf", 0, READER)


def test_a_pdf_with_an_attachment_is_refused() -> None:
    spec = b"<< /Type /Filespec /F (a.exe) /EF << /F 4 0 R >> >>"
    names = b"<< /EmbeddedFiles << /Names [(a.exe) %b] >> >>" % spec
    catalog = b"<< /Type /Catalog /Pages 2 0 R /Names %b >>" % names
    data = b"<< /Type /EmbeddedFile /Length 2 >>\nstream\nMZ\nendstream"
    with pytest.raises(ActiveContentError):
        parse(pdf_objects(catalog, PAGES, PAGE, data), PDF_MIME, ".pdf", 0, READER)


def test_a_pdf_with_too_many_pages_is_refused() -> None:
    assert parse(blank_pdf(3), PDF_MIME, ".pdf", 0, READER).next_page is None
    with pytest.raises(DocumentLimitError):
        parse(blank_pdf(documents.MAX_PAGES + 1), PDF_MIME, ".pdf", 0, READER)


def test_a_page_of_absurd_size_is_rendered_small() -> None:
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 14000 14000] >>"
    pdf = pypdfium2.PdfDocument(pdf_objects(b"<< /Type /Catalog /Pages 2 0 R >>", PAGES, page))
    assert max(documents._rendered(pdf[0]).size) <= documents.MAX_PAGE_PIXELS + 1


def test_scanned_pages_are_read_in_portions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(documents, "OCR_PAGES_PER_JOB", 2)
    content = scanned_pdf(5)
    seen: list[list[int]] = []
    page: int | None = 0
    while page is not None:
        parsed = parse(content, PDF_MIME, ".pdf", page, READER)
        seen.append(list(parsed.scans))
        page = parsed.next_page
    assert seen == [[1, 2], [3, 4], [5]]


def test_the_time_budget_leaves_pages_for_the_next_job() -> None:
    answers: Iterator[bool] = iter((True, False))
    reader = PageReader(lambda _: [], lambda: next(answers))
    assert parse(scanned_pdf(3), PDF_MIME, ".pdf", 0, reader).next_page == 1


# -- text --------------------------------------------------------------------------


def test_text_over_the_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(documents, "MAX_TEXT_CHARS", 100)
    with pytest.raises(DocumentLimitError):
        parse(b"word " * 50, "text/plain", ".txt", 0, READER)


def test_csv_repeats_its_header_and_json_keeps_lines() -> None:
    rows = "name,sum\n" + "".join(f"item {number},{number}\n" for number in range(900))
    chunks = parse(rows.encode(), "text/csv", ".csv", 0, READER).chunks
    assert len(chunks) > 1
    assert all("name" in chunk.text.splitlines()[0] for chunk in chunks)
    assert '"a": 1' in text_of(parse(b'{"a":1}', "application/json", ".json", 0, READER))
