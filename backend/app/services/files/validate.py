"""Upload validation (C8 D1): allowlist, size caps and container guards.

Pure functions over bytes; no database and no vault. The same guards run again
in the worker before parsing (fail-closed twice).
"""

from __future__ import annotations

import lzma
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from typing import Final

from PIL import Image

from app.core.errors import ApiError
from app.services.files.detect import SNIFF_BYTES

#: How the true type is detected (C8: libmagic on content, never the name).
TypeDetector = Callable[[bytes], str]

#: Caps of C8: image 15 MB and 8000x8000 px, document 25 MB.
IMAGE_MAX_BYTES: Final = 15 * 1024 * 1024
DOCUMENT_MAX_BYTES: Final = 25 * 1024 * 1024
IMAGE_MAX_SIDE: Final = 8000
#: Pillow may use these decoders and no other.
IMAGE_FORMATS: Final = ("PNG", "JPEG", "WEBP")

#: Allowlist (C8): png/jpg/webp, pdf, txt/md/csv/json/log, docx, xlsx.
IMAGE_MIMES: Final = frozenset({"image/png", "image/jpeg", "image/webp"})
DOCX_MIME: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OFFICE_MIMES: Final = frozenset({DOCX_MIME, XLSX_MIME})
PDF_MIME: Final = "application/pdf"
#: What libmagic answers for txt, md, csv, json and log; the content decides, not the name.
TEXT_MIMES: Final = frozenset(
    {
        "text/plain",
        "text/csv",
        "text/markdown",
        "application/json",
        "application/x-ndjson",
        "application/csv",
    }
)
#: Generic answers for a zip whose first entry is not the content types part.
ZIP_MIMES: Final = frozenset({"application/zip", "application/octet-stream"})
#: The main part names the kind of an office container.
OFFICE_PARTS: Final = {"word/document.xml": DOCX_MIME, "xl/workbook.xml": XLSX_MIME}
#: Repository import only (Phase 13 D6): check_upload() never accepts it.
REPOSITORY_MIME: Final = "application/zip"
DOCUMENT_MIMES: Final = frozenset({PDF_MIME}) | TEXT_MIMES | OFFICE_MIMES
ALLOWED_MIMES: Final = IMAGE_MIMES | DOCUMENT_MIMES

#: Zip guards of C8: ratio <= 100:1, entries <= 10k, nesting <= 3.
ZIP_MAX_RATIO: Final = 100
ZIP_MAX_ENTRIES: Final = 10_000
ZIP_MAX_NESTING: Final = 3
#: What the standard library raises for a damaged or encrypted archive.
DAMAGED_ARCHIVE: Final = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    NotImplementedError,
    EOFError,
    RuntimeError,
    ValueError,
    OSError,
)
#: The part that holds the macros of an office file.
MACRO_PART: Final = "vbaproject.bin"


@dataclass(frozen=True)
class UploadCheck:
    """The validated facts of one upload."""

    mime: str
    size: int
    is_image: bool


def _reject(code: str) -> ApiError:
    return ApiError(422, code)


def check_upload(content: bytes, *, detect: TypeDetector) -> UploadCheck:
    """Every check of an upload (backend) and of a job before parsing (worker)."""

    def resolved(head: bytes) -> str:
        mime = detect(head)
        return office_mime(content) or mime if mime in ZIP_MIMES else mime

    check = check_type_and_size(content[:SNIFF_BYTES], len(content), detect=resolved)
    if check.is_image:
        check_image(content)
    elif check.mime in OFFICE_MIMES:
        check_zip_container(content)
        if office_mime(content) != check.mime:
            raise _reject("FILE_TYPE_REJECTED")
    return check


def check_repository(content: bytes) -> UploadCheck:
    """An archive for the repository import; its members are checked in the sandbox."""
    if not content:
        raise _reject("EMPTY_FILE")
    if len(content) > DOCUMENT_MAX_BYTES:
        raise ApiError(413, "FILE_TOO_LARGE")
    if not zipfile.is_zipfile(BytesIO(content)) or office_mime(content) is not None:
        raise _reject("FILE_TYPE_REJECTED")
    return UploadCheck(REPOSITORY_MIME, len(content), is_image=False)


def office_mime(content: bytes) -> str | None:
    """The office type named by the main part of a zip container; None for other files."""
    if not content.startswith(b"PK\x03\x04"):
        return None
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            names = set(archive.namelist())
    except DAMAGED_ARCHIVE:
        return None
    found = [mime for part, mime in OFFICE_PARTS.items() if part in names]
    return found[0] if len(found) == 1 else None


def check_type_and_size(head: bytes, size: int, *, detect: TypeDetector) -> UploadCheck:
    """True type by the detector, allowlist and the size cap of that type."""
    if size <= 0:
        raise _reject("EMPTY_FILE")
    mime = detect(head[:SNIFF_BYTES])
    if mime not in ALLOWED_MIMES:
        raise _reject("FILE_TYPE_REJECTED")
    cap = IMAGE_MAX_BYTES if mime in IMAGE_MIMES else DOCUMENT_MAX_BYTES
    if size > cap:
        raise ApiError(413, "FILE_TOO_LARGE")
    return UploadCheck(mime=mime, size=size, is_image=mime in IMAGE_MIMES)


def check_zip_container(content: bytes) -> None:
    """Guards for the zip-based office formats (C8: bombs and nesting)."""
    try:
        archive = zipfile.ZipFile(BytesIO(content))
    except DAMAGED_ARCHIVE:
        raise _reject("FILE_TYPE_REJECTED") from None
    with archive:
        infos = archive.infolist()
        if len(infos) > ZIP_MAX_ENTRIES:
            raise _reject("ZIP_TOO_MANY_ENTRIES")
        if any(info.filename.casefold().endswith(MACRO_PART) for info in infos):
            raise _reject("ACTIVE_CONTENT")
        compressed = sum(info.compress_size for info in infos) or 1
        uncompressed = sum(info.file_size for info in infos)
        if uncompressed / compressed > ZIP_MAX_RATIO:
            raise _reject("ZIP_DECOMPRESSION_BOMB")
        if _zip_depth(content) > ZIP_MAX_NESTING:
            raise _reject("ZIP_NESTED_TOO_DEEP")


def _zip_depth(content: bytes, depth: int = 0) -> int:
    """Deepest chain of zip members that are zip containers themselves.

    Only members within the document size cap are followed; the ratio and
    entry caps above already bound the rest fail-closed.
    """
    if not content.startswith(b"PK\x03\x04"):
        return depth
    best = depth
    try:
        archive = zipfile.ZipFile(BytesIO(content))
    except DAMAGED_ARCHIVE:
        return depth
    with archive:
        for info in archive.infolist():
            if info.file_size > DOCUMENT_MAX_BYTES:
                continue
            try:
                member = archive.read(info)
            except (KeyError, *DAMAGED_ARCHIVE):
                raise _reject("ZIP_DECOMPRESSION_BOMB") from None
            if member.startswith(b"PK\x03\x04"):
                best = max(best, _zip_depth(member, depth + 1))
            if best > ZIP_MAX_NESTING:
                return best
    return best


def check_image(content: bytes) -> None:
    """Image dimension cap and decodability (C8: 8000x8000, truncated refused).

    Pillow's global pixel guard is armed explicitly; a truncated or corrupt
    image raises and is refused fail-closed.
    """
    Image.MAX_IMAGE_PIXELS = IMAGE_MAX_SIDE * IMAGE_MAX_SIDE
    try:
        # The header alone names the size: a bomb is refused before anything is decoded.
        with Image.open(BytesIO(content), formats=IMAGE_FORMATS) as image:
            width, height = image.size
            if width > IMAGE_MAX_SIDE or height > IMAGE_MAX_SIDE:
                raise ApiError(413, "IMAGE_TOO_LARGE")
            image.verify()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ApiError(413, "IMAGE_TOO_LARGE") from None
    except (OSError, ValueError, SyntaxError):
        raise _reject("IMAGE_UNREADABLE") from None
