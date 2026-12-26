"""Upload validation tests (C8 D10): spoofing, caps, image and zip guards."""

from __future__ import annotations

import io
import zipfile

import pytest
from PIL import Image

from app.core.errors import ApiError
from app.services.files import validate
from app.services.files.detect import SNIFF_BYTES


def detect_as(mime: str) -> validate.TypeDetector:
    def detect(head: bytes) -> str:
        return mime

    return detect


def png_bytes(width: int = 20, height: int = 10) -> bytes:
    image = Image.new("RGB", (width, height), color=(10, 20, 30))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def fake_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<doc/>")
    return buffer.getvalue()


def test_allowed_types_pass_the_allowlist() -> None:
    for mime in sorted(validate.ALLOWED_MIMES):
        head = b"\x00" * SNIFF_BYTES
        check = validate.check_type_and_size(head, 100, detect=detect_as(mime))
        assert check.mime == mime
        assert check.is_image == (mime in validate.IMAGE_MIMES)


def test_renamed_executable_is_rejected_by_true_type() -> None:
    """A .png name never matters: the content says application/x-dosexec."""
    with pytest.raises(ApiError) as caught:
        validate.check_type_and_size(b"MZ\x90\x00", 4, detect=detect_as("application/x-dosexec"))
    assert caught.value.code == "FILE_TYPE_REJECTED"


def test_empty_upload_is_rejected() -> None:
    with pytest.raises(ApiError) as caught:
        validate.check_type_and_size(b"", 0, detect=detect_as("image/png"))
    assert caught.value.code == "EMPTY_FILE"


def test_size_cap_depends_on_the_type() -> None:
    too_big = b"\x00" * (validate.IMAGE_MAX_BYTES + 1)
    with pytest.raises(ApiError) as image_case:
        validate.check_type_and_size(
            too_big[:SNIFF_BYTES], len(too_big), detect=detect_as("image/png")
        )
    assert (image_case.value.status_code, image_case.value.code) == (413, "FILE_TOO_LARGE")
    within_document = b"\x00" * validate.DOCUMENT_MAX_BYTES
    check = validate.check_type_and_size(
        within_document[:SNIFF_BYTES], len(within_document), detect=detect_as("text/plain")
    )
    assert check.size == validate.DOCUMENT_MAX_BYTES


def test_image_dimension_cap() -> None:
    with pytest.raises(ApiError) as caught:
        validate.check_image(png_bytes(width=8001, height=4))
    assert caught.value.code == "IMAGE_TOO_LARGE"


def test_truncated_image_is_refused() -> None:
    content = png_bytes()
    half = content[: len(content) // 2]
    with pytest.raises(ApiError) as caught:
        validate.check_image(half)
    assert caught.value.code == "IMAGE_UNREADABLE"


def test_valid_image_passes() -> None:
    validate.check_image(png_bytes())


def test_zip_bomb_is_refused_by_ratio() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("huge.bin", b"\x00" * 2_000_000)
    with pytest.raises(ApiError) as caught:
        validate.check_zip_container(buffer.getvalue())
    assert caught.value.code == "ZIP_DECOMPRESSION_BOMB"


def test_zip_with_too_many_entries_is_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for number in range(validate.ZIP_MAX_ENTRIES + 1):
            archive.writestr(f"e{number}", b"x")
    with pytest.raises(ApiError) as caught:
        validate.check_zip_container(buffer.getvalue())
    assert caught.value.code == "ZIP_TOO_MANY_ENTRIES"


def test_deeply_nested_zips_are_refused() -> None:
    def nest(depth: int) -> bytes:
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as archive:
            if depth == 0:
                archive.writestr("leaf.txt", b"data")
            else:
                archive.writestr("layer.zip", nest(depth - 1))
        return inner.getvalue()

    with pytest.raises(ApiError) as caught:
        validate.check_zip_container(nest(validate.ZIP_MAX_NESTING + 1))
    assert caught.value.code == "ZIP_NESTED_TOO_DEEP"


def test_valid_office_container_passes() -> None:
    validate.check_zip_container(fake_zip())


def test_a_container_with_damaged_data_is_refused() -> None:
    """Found by fuzzing: a broken deflate stream is a rejected upload, not a server error."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"<w:document/>" * 20)
    content = bytearray(buffer.getvalue())
    start = content.index(b"word/document.xml") + len(b"word/document.xml")
    content[start : start + 8] = b"\xff" * 8
    with pytest.raises(ApiError) as caught:
        validate.check_zip_container(bytes(content))
    assert caught.value.status_code == 422
