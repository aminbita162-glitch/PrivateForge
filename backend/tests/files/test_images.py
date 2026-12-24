"""D3, D10: what is hidden in a picture, and what a decoded picture no longer carries."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from app.core.errors import ApiError
from app.services.files.images import (
    Assessment,
    Reading,
    Word,
    assess,
    is_candidate,
    is_reliable,
    parse_readings,
    sanitized_png,
)
from app.services.files.validate import IMAGE_FORMATS, check_image
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.ruleset import default_ruleset
from app.workers.imagetask import decode

SIZE = (600, 100)
ENGINE = PrivacyEngine(default_ruleset())


async def find(text: str) -> list[Span]:
    return ENGINE.analyze(text)


def word(text: str, left: float, right: float, confidence: float = 95.0) -> Word:
    box = ((left, 40.0), (right, 40.0), (right, 60.0), (left, 60.0))
    return Word(text, box, confidence, line=0)


def reading(*words: Word, engine: str = "tesseract", failed: bool = False) -> Reading:
    return Reading(engine, "original", failed, words)


def pixel(found: Assessment, x: int, y: int = 50) -> tuple[int, ...]:
    white = Image.new("RGB", SIZE, (255, 255, 255)).tobytes()
    with Image.open(io.BytesIO(sanitized_png(white, SIZE, found.areas))) as image:
        value = image.convert("RGB").getpixel((x, y))
    assert isinstance(value, tuple)
    return value


BLACK, WHITE = (0, 0, 0), (255, 255, 255)


@pytest.mark.parametrize(
    ("token", "confidence", "hidden"),
    [
        ("deployment", 95, False),
        ("deployment", 40, False),
        ("12345678", 99, True),
        ("a1B2c3D4e5F6g7", 99, True),
        ("0123456789ab", 99, True),
        ("ab12cd34", 95, False),
        # An AWS key that lost one character, also behind the name of its variable.
        ("AKIA" + "QVEXHDKOQGULYWZ", 99, True),
        ("AWS_ACCESS_KEY_ID=AKIA" + "QVEXHDKOQGULYWZ", 92, True),
        ("AWS_SECRET_ACCESS_KEY", 95, False),
        ("CONFIGURATION", 95, False),
        # Random passwords without a digit, and names that only look a little like them.
        ("xWWBtog#!QYydEGJ!r", 92, True),
        ("qWeRTyuPLkjHGfdSAz", 92, True),
        ("KeyService.unlock()", 95, False),
        ("JavaScript/TypeScript", 95, False),
        ("ConversationPurger", 95, False),
        ("Re-Authentication:", 95, False),
        ("Vazirmatn-Regular.ttf", 95, False),
        ("ab12cd34", 69, True),
        ("ab12cd3", 10, False),
    ],
)
def test_candidates(token: str, confidence: float, hidden: bool) -> None:
    assert is_candidate(token, confidence) is hidden


@pytest.mark.parametrize(
    "text",
    [
        "https://admin:OHqDRHZnGqeGerepo.internal.example.com/settings",
        "ht tp s: //admin: OHqDRHZnGqeGerepo. internal. example. com/settings",
    ],
)
async def test_a_misread_login_in_an_address_is_hidden(text: str) -> None:
    """OCR reads the @ as a letter, so the rule for whole addresses cannot match."""
    found = await assess([reading(word(text, 10, 500))], find)
    assert pixel(found, 60) == pixel(found, 490) == BLACK
    assert "url_credentials" in found.counts


@pytest.mark.parametrize("text", ["http://localhost:8080/path", "see http://example.com today"])
async def test_a_port_is_not_a_password(text: str) -> None:
    found = await assess([reading(word(text, 10, 500))], find)
    assert "url_credentials" not in found.counts


async def test_a_wide_badly_read_word_is_hidden_with_its_surroundings() -> None:
    """Six characters were read where eleven digits stand, and the box ends too early."""
    found = await assess([reading(word("914024", 100, 240, confidence=37))], find)
    assert pixel(found, 170) == pixel(found, 280) == BLACK


async def test_what_nobody_can_read_is_hidden() -> None:
    """One engine sees nothing on a line and the other one reads junk: the content is unknown."""
    junk = reading(word("ey", 100, 130, confidence=44))
    assert pixel(await assess([junk, reading(engine="rapidocr")], find), 115) == BLACK
    unsure = reading(word("they are", 90, 200, confidence=60), engine="rapidocr")
    assert pixel(await assess([junk, unsure], find), 115) == BLACK
    good = reading(word("they are here", 90, 300), engine="rapidocr")
    assert pixel(await assess([junk, good], find), 115) == WHITE


async def test_a_secret_that_was_read_in_pieces_is_hidden_as_a_whole() -> None:
    pieces = [
        word("\u06f22!", 100, 130, confidence=47),
        word("\u06f51172", 140, 240, confidence=62),
        word("02", 250, 270, confidence=77),
        word("label", 350, 390, confidence=77),
    ]
    found = await assess([reading(*pieces)], find)
    assert {pixel(found, x) for x in (80, 115, 135, 190, 245, 260, 290)} == {BLACK}
    assert pixel(found, 370) == WHITE


async def test_the_rest_of_a_well_read_secret_goes_with_it() -> None:
    """The OCR saw a blank inside the token; the second half alone would look harmless."""
    line = word("token gho_YZijr4vqyPOinwvXA7tFwrLH ZUiGtbotLWq and more text", 0, 590)
    found = await assess([reading(line, engine="rapidocr")], find)
    assert {pixel(found, x) for x in range(70, 460, 10)} == {BLACK}
    assert pixel(found, 15) == pixel(found, 560) == WHITE


async def test_a_line_that_the_other_engine_reads_right_to_left_is_hidden_whole() -> None:
    secret = "ghp_" + "a1B2" * 9
    line = word(f"xx yy zz {secret}", 10, 590)
    persian = word("\u0631\u0645\u0632", 540, 580)
    alone = await assess([reading(line, engine="rapidocr")], find)
    assert pixel(alone, 15) == WHITE
    both = await assess([reading(line, engine="rapidocr"), reading(persian)], find)
    assert pixel(both, 15) == pixel(both, 585) == BLACK


def test_reliability_needs_every_engine() -> None:
    good, weak = word("hello", 0, 50), word("hello", 0, 50, confidence=54)
    assert is_reliable([reading(good), reading(good, engine="rapidocr")])
    assert not is_reliable([])
    assert not is_reliable([reading()])
    assert not is_reliable([reading(good), reading(weak, engine="rapidocr")])
    assert not is_reliable([reading(good), reading(good, engine="rapidocr", failed=True)])


@pytest.mark.parametrize(
    "rows",
    [
        {},
        ["x"],
        [{"engine": "e", "view": "v", "failed": False, "words": "x"}],
        [
            {
                "engine": "e",
                "view": "v",
                "failed": False,
                "words": [{"text": "a", "polygon": [[0, 0]], "confidence": 1, "line": 0}],
            }
        ],
    ],
)
def test_output_of_the_sandbox_is_checked(rows: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        parse_readings(rows)


def test_the_vulnerable_part_of_pillow_is_not_used(pytestconfig: pytest.Config) -> None:
    """GHSA-rr9w-vmjp-9cg9 has no fixed release; it needs ImageMath and a TIFF file (KG-043)."""
    for source in (pytestconfig.rootpath / "app").rglob("*.py"):
        assert "ImageMath" not in source.read_text(encoding="utf-8"), source.name
    assert set(IMAGE_FORMATS) == {"PNG", "JPEG", "WEBP"}
    buffer = io.BytesIO()
    Image.new("I", (1, 1)).save(buffer, format="TIFF")
    with pytest.raises(ApiError):
        check_image(buffer.getvalue())


def test_metadata_does_not_survive(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[0x010E] = "description with a name"
    exif.get_ifd(0x8825)[2] = (35.0, 41.0, 21.0)
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (64, 32), (200, 10, 10)).save(
        source, exif=exif, icc_profile=b"profile", comment=b"a comment"
    )
    with Image.open(source) as original:
        assert original.getexif().get_ifd(0x8825)
    clean = decode(source)
    assert dict(clean.getexif()) == {}
    result = sanitized_png(clean.tobytes(), clean.size, [])
    with Image.open(io.BytesIO(result)) as image:
        assert image.info == {}
    for trace in (b"description", b"profile", b"a comment", b"eXIf", b"iCCP", b"tEXt"):
        assert trace not in result
