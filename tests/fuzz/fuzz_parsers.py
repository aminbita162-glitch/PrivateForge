"""Fuzzing of everything that reads bytes of strangers (Phase 17 D1).

Targets: pdf, docx, xlsx, zip (repository import), upload (the checks of the API) and redactor.
The stream parser of the browser has its own: frontend/tests/sse-fuzz.test.ts. Atheris has no wheel
for arm64, so Hypothesis makes the inputs on both architectures: valid files with damaged bytes
or damaged inner parts, and texts from pieces that the rules look for.

What must hold: an error is one of the kinds the caller handles, results keep the limits of C8,
one input takes less than its time limit, and no parser opens a connection, starts a program or
writes a file.

    python fuzz_parsers.py --examples 60            smoke test, always the same inputs (CI)
    python fuzz_parsers.py --seconds 300 --seed 7   nightly: new inputs until the time is over
"""

from __future__ import annotations

import argparse
import importlib
import io
import os
import re
import string
import sys
import time
import warnings
import zipfile
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from itertools import pairwise
from typing import Final

import docx
from hypothesis import HealthCheck, given, seed, settings
from hypothesis import strategies as st
from PIL import Image

from app.core.errors import ApiError
from app.services.files import repository, validate
from app.services.files.chunking import MAX_CHUNKS
from app.services.files.documents import MAX_PAGES, MAX_TEXT_CHARS, PageReader, parse
from app.services.files.repository import RepositoryRefusedError
from app.services.files.validate import DOCX_MIME, PDF_MIME, XLSX_MIME
from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.masker import mask
from app.services.privacy.pseudonyms import PseudonymBook
from app.services.privacy.ruleset import default_ruleset

openpyxl = importlib.import_module("openpyxl")

#: The sandbox has 60 s and more; a small damaged file must not need a tenth of that.
TIME_LIMIT: Final = timedelta(seconds=5)
READER: Final = PageReader(lambda _: [], lambda: True)
ENGINE: Final = PrivacyEngine(default_ruleset())
PEPPER: Final = bytes(range(32))
_MARK: Final = re.compile(r"\[SECRET:[a-z_]+:[0-9a-f]{4}\]")
_WRITE_FLAGS: Final = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_FORBIDDEN: Final = frozenset(
    {"socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system", "os.exec"}
)


class EscapeError(BaseException):
    """A parser tried something that only the application may do; no handler may swallow it."""


class _Guard:
    """Audit hook, active only while a target runs."""

    def __init__(self) -> None:
        self.active = False
        sys.addaudithook(self)

    def __call__(self, event: str, arguments: tuple[object, ...]) -> None:
        if not self.active:
            return
        if event in _FORBIDDEN:
            raise EscapeError(event)
        if event == "open" and isinstance(flags := arguments[2], int) and flags & _WRITE_FLAGS:
            raise EscapeError(event)


GUARD: Final = _Guard()


# -- valid files ---------------------------------------------------------------------


def _docx() -> bytes:
    document = docx.Document()
    document.add_heading("Report", level=1)
    document.add_paragraph("First paragraph with some words.")
    table = document.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "name"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx() -> bytes:
    book = openpyxl.Workbook()
    book.active.append(["name", "sum", 1.5, None])
    book.active.append(["rent", "=1+1", True, "x"])
    book.create_sheet("second").append(["y"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _pdf() -> bytes:
    text = b"BT /F1 12 Tf 20 100 Td (A line of text that is long enough) Tj ET"
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%b\nendstream" % (len(text), text),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    out, offsets = b"%PDF-1.7\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%b\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    trailer = b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % len(out)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + table + trailer


def _scanned_pdf() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), (10, 120, 200)).save(buffer, format="PDF")
    return buffer.getvalue()


def _repository() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("src/app.py", "class A:\n    def run(self) -> None:\n        pass\n" * 20)
        archive.writestr("src/view.tsx", "export function View() { return <b>x</b>; }\n")
        archive.writestr("run.sh", "main() { echo hi; }\nmain\n")
        archive.writestr("data.json", '{"a": [1, 2, {"b": null}]}')
        archive.writestr(".env", "KEY=value")
    return buffer.getvalue()


def _pictures() -> list[bytes]:
    found = []
    for kind in ("PNG", "JPEG", "WEBP"):
        buffer = io.BytesIO()
        Image.new("RGB", (24, 12), (40, 50, 60)).save(buffer, format=kind)
        found.append(buffer.getvalue())
    return found


# -- damage --------------------------------------------------------------------------

_TOKENS: Final = (
    b"\x00", b"\xff" * 4, b"\x7f\xff\xff\xff", b"PK\x03\x04", b"PK\x01\x02", b"../",
    b"<!DOCTYPE x [", b"<!ENTITY a 'b'>", b"&a;", b"%PDF-", b"endobj", b"/JS", b"<<", b">>",
    b"/Kids [2 0 R]", b"-1", b"99999999999", b"w:tbl", b"<c r='XFD1048576'>", b"\xed\xa0\x80",
)  # fmt: skip


@st.composite
def _damaged(draw: st.DrawFn, content: bytes) -> bytes:
    """The bytes with a few places changed, cut out, repeated or filled with special tokens."""
    data = bytearray(content)
    for _ in range(draw(st.integers(0, 6))):
        at = draw(st.integers(0, len(data)))
        length = draw(st.integers(0, 64))
        kind = draw(st.sampled_from(("flip", "cut", "repeat", "token", "random", "end")))
        if kind == "flip" and at < len(data):
            data[at] ^= 1 << draw(st.integers(0, 7))
        elif kind == "cut":
            del data[at : at + length]
        elif kind == "repeat":
            data[at:at] = data[at : at + length] * draw(st.integers(1, 50))
        elif kind == "token":
            data[at : at + draw(st.integers(0, 4))] = draw(st.sampled_from(_TOKENS))
        elif kind == "random":
            data[at:at] = draw(st.binary(max_size=32))
        elif kind == "end":
            del data[at:]
    return bytes(data)


@st.composite
def _damaged_container(draw: st.DrawFn, content: bytes) -> bytes:
    """A zip whose directory is right, but whose parts, names or sizes are not."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    chosen = draw(st.sampled_from(sorted(parts)))
    parts[chosen] = draw(_damaged(parts[chosen]))
    if draw(st.booleans()):
        name = draw(
            st.one_of(st.text(max_size=20), st.sampled_from(["../x", "/x", "a\\..\\b", "x/"]))
        )
        parts[name or "x"] = draw(st.binary(max_size=200))
    buffer = io.BytesIO()
    method = draw(st.sampled_from((zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buffer, "w", method) as archive:
            for name, data in parts.items():
                archive.writestr(name.encode("utf-8", "replace").decode(), data)
    return draw(st.one_of(st.just(buffer.getvalue()), _damaged(buffer.getvalue())))


def _files(*valid: bytes) -> st.SearchStrategy[bytes]:
    found: list[st.SearchStrategy[bytes]] = [_damaged(content) for content in valid]
    found += [_damaged_container(item) for item in valid if item.startswith(b"PK")]
    return st.one_of(found)


_PIECES: Final = (
    "password: ", "token=", "Bearer ", "Authorization: ", "https://user:pw@example.org/", "+49 30 ",
    "sara@example.org", "-----BEGIN ", "PRIVATE KEY-----", "[SECRET:password:0000]", "<EMAIL_1>",
    "<PERSON_", "0912", "IR", "DE", "```", "\u200c", "\u202e", "\u0661\u0662\u0663", "\ufeff", "\n",
)  # fmt: skip
_ALPHABET: Final = string.ascii_letters + string.digits + "+/=_-."
_texts: Final = st.lists(
    st.one_of(
        st.sampled_from(_PIECES),
        st.text(max_size=30),
        st.text(alphabet=_ALPHABET, min_size=16, max_size=80),
        st.text(alphabet=string.digits + " -", max_size=30),
    ),
    max_size=30,
).map("".join)


# -- targets ------------------------------------------------------------------------


def document(mime: str, suffix: str, content: bytes) -> None:
    """Every ordinary error ends the job as ERROR; what comes out keeps the limits."""
    try:
        parsed = parse(content, mime, suffix, 0, READER)
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - the sandbox turns every error into the status ERROR
        return
    assert len(parsed.chunks) <= MAX_CHUNKS
    assert parsed.chars <= MAX_TEXT_CHARS
    assert len(parsed.scans) <= MAX_PAGES


def archive(content: bytes) -> None:
    """The user is told a reason, so there is only one kind of error."""
    refusal, found = "", None
    try:
        found = repository.parse(content)
    except RepositoryRefusedError as exc:
        refusal = exc.code
    if found is None:
        assert re.fullmatch(r"REPO_[A-Z_]+", refusal)
        return
    assert found.files
    assert len(found.chunks) <= MAX_CHUNKS
    for path, _ in found.files:
        assert ".." not in path.split("/")
        assert not path.startswith("/")


def _known(kind: str, _head: bytes) -> str:
    return kind


def upload(content: bytes) -> None:
    """The checks run in the backend process: anything but an ApiError would be a crash."""
    kinds = ("application/zip", PDF_MIME, "image/png", "image/jpeg", "image/webp", "text/plain")
    checks: list[Callable[[], object]] = [partial(validate.check_repository, content)]
    checks += [
        partial(validate.check_upload, content, detect=partial(_known, kind)) for kind in kinds
    ]
    for check in checks:
        status = 0
        try:
            check()
        except ApiError as exc:
            status = exc.status_code
        assert status in (0, 413, 422)


def redactor(text: str) -> None:
    spans = ENGINE.analyze(text)
    assert all(0 <= span.start < span.end <= len(text) for span in spans)
    assert all(left.end <= right.start for left, right in pairwise(spans))
    masked = _without_secrets(text)
    again = _without_secrets(masked)
    # Text is masked again on its way out (C7). What stands right behind a mark may be masked
    # then as well, but no mark may be lost.
    assert set(_MARK.findall(masked)) <= set(_MARK.findall(again))


def _without_secrets(text: str) -> str:
    found = [span for span in ENGINE.analyze(text) if span.span_class == SpanClass.S]
    return mask(text, found, PEPPER, PseudonymBook())


@dataclass(frozen=True)
class Target[T]:
    run: Callable[[T], None]
    inputs: st.SearchStrategy[T]

    def once(self, number: int, examples: int) -> None:
        """`examples` inputs that depend on `number` only."""

        def guarded(value: T) -> None:
            GUARD.active = True
            try:
                self.run(value)
            finally:
                GUARD.active = False

        options = settings(
            max_examples=examples,
            deadline=TIME_LIMIT,
            database=None,
            print_blob=False,
            suppress_health_check=list(HealthCheck),
        )
        seed(number)(options(given(self.inputs)(guarded)))()


def targets() -> dict[str, Target[bytes] | Target[str]]:
    office = {"docx": (DOCX_MIME, _docx()), "xlsx": (XLSX_MIME, _xlsx())}
    pdfs = (_pdf(), _scanned_pdf())
    found: dict[str, Target[bytes] | Target[str]] = {
        "pdf": Target(partial(document, PDF_MIME, ".pdf"), _files(*pdfs)),
        "zip": Target(archive, _files(_repository())),
        "upload": Target(upload, _files(_docx(), _xlsx(), _repository(), _pdf(), *_pictures())),
        "redactor": Target(redactor, _texts),
    }
    for name, (mime, content) in office.items():
        found[name] = Target(partial(document, mime, f".{name}"), _files(content))
    return found


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="fuzz the parsers and the redactor")
    parser.add_argument("--examples", type=int, default=200, help="inputs per round")
    parser.add_argument("--seconds", type=float, default=0.0, help="time per target; 0 = one round")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("target", nargs="*")
    args = parser.parse_args(argv)
    # Libraries warn about damaged files; that is their job.
    warnings.simplefilter("ignore")
    known = targets()
    for name in args.target or sorted(known):
        started, rounds = time.monotonic(), 0
        while rounds == 0 or time.monotonic() - started < args.seconds:
            number = zlib.crc32(f"{args.seed}:{name}:{rounds}".encode())
            sys.stdout.write("") if rounds else sys.stdout.write(
                f"fuzz {name}: first seed {number}\n"
            )
            sys.stdout.flush()
            known[name].once(number, args.examples)
            rounds += 1
        seconds = time.monotonic() - started
        sys.stdout.write(f"PASS: fuzz {name}: {rounds} x {args.examples} inputs, {seconds:.0f} s\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
