"""Persian identifiers, names and addresses."""

import pytest

from app.services.privacy.detectors.persian import (
    PersianDetector,
    is_card_number,
    is_iranian_iban,
    is_national_id,
)
from app.services.privacy.normalize import normalize
from app.services.privacy.ruleset import default_ruleset
from tests.privacy.samples import card_number, iranian_iban, national_id

NID = national_id("012345678")
CARD = card_number("603799123456789")
IBAN = iranian_iban("0170000000123456789012")
ZWNJ = "\u200c"
TO_PERSIAN = str.maketrans(
    "0123456789", "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9"
)


def _found(text: str) -> set[tuple[str, str]]:
    detections = PersianDetector(default_ruleset()).detect(normalize(text))
    return {(item.kind, item.value) for item in detections}


def test_known_checksums() -> None:
    assert is_national_id("0499370899")
    assert not is_national_id("0499370898")
    assert not is_national_id("1111111111")
    assert not is_national_id("049937089")
    assert is_card_number("4111111111111111")
    assert not is_card_number("4111111111111112")
    assert not is_card_number("0000000000000000")
    assert not is_card_number("42")
    assert is_iranian_iban("IR820540102680020817909002")
    assert not is_iranian_iban("IR830540102680020817909002")
    assert not is_iranian_iban("DE820540102680020817909002")


@pytest.mark.parametrize("remainder_case", ["000000001", "100000001", "123456789", "987654321"])
def test_every_wrong_control_digit_is_rejected(remainder_case: str) -> None:
    valid = national_id(remainder_case)
    accepted = [digit for digit in "0123456789" if is_national_id(valid[:9] + digit)]
    assert accepted == [valid[9]]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"کد ملی {NID} است", ("NID", NID)),
        (f"کد ملی {NID.translate(TO_PERSIAN)}", ("NID", NID)),
        (f"{NID[:3]}-{NID[3:9]}-{NID[9]}", ("NID", NID)),
        ("تماس 09123456789", ("PHONE", "09123456789")),
        ("+98 912 345 6789", ("PHONE", "09123456789")),
        ("00989123456789", ("PHONE", "09123456789")),
        ("021-88776655", ("PHONE", "02188776655")),
        (f"کارت {CARD}", ("CARD", CARD)),
        (" ".join(CARD[i : i + 4] for i in range(0, 16, 4)), ("CARD", CARD)),
        (f"12 {CARD} 34", ("CARD", CARD)),
        (f"شبا {IBAN}", ("IBAN", IBAN)),
        (IBAN[:4] + " " + " ".join(IBAN[i : i + 4] for i in range(4, 26, 4)), ("IBAN", IBAN)),
    ],
)
def test_identifiers_are_found_with_a_canonical_value(text: str, expected: tuple[str, str]) -> None:
    assert expected in _found(text)


@pytest.mark.parametrize(
    "text",
    [
        NID[:9] + str((int(NID[9]) + 1) % 10),
        CARD[:15] + str((int(CARD[15]) + 1) % 10),
        IBAN[:25] + str((int(IBAN[25]) + 1) % 10),
        f"x{NID}",
        "0812345678",
        "00000000000018",
    ],
)
def test_wrong_checksums_and_shapes_are_ignored(text: str) -> None:
    assert _found(text) == set()


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("دیروز علی محمدی آمد", "علی محمدی"),
        ("آقای رضایی زنگ زد", "رضایی"),
        (f"خانم مریم حسین{ZWNJ}زاده آمد", "مریم حسینزاده"),
        ("نام: سارا کریمی", "سارا کریمی"),
        ("با علي محمدي حرف زدم", "علی محمدی"),
        ("دیروز با پویا نوری درباره پروژه حرف زدم", "پویا نوری"),
        ("دیروز با بردیا جعفری حرف زدم", "بردیا جعفری"),
        ("خانم تینا کریمی آمد", "تینا کریمی"),
        ("آقای شکوهمند امروز آمد", "شکوهمند"),
        ("نام: بردیا شکوهمند", "بردیا شکوهمند"),
    ],
)
def test_names_are_found(text: str, name: str) -> None:
    assert ("PERSON", name) in _found(text)


@pytest.mark.parametrize("text", ["امروز هوا خوب است", "این یک متن ساده است", "نام: ندارد"])
def test_ordinary_persian_words_are_not_names(text: str) -> None:
    assert _found(text) == set()


def test_address_is_found() -> None:
    text = "نشانی: تهران، خیابان ولیعصر، کوچه بهار، پلاک ۱۲، واحد ۳"
    assert ("ADDR", "تهران، خیابان ولیعصر، کوچه بهار، پلاک 12، واحد 3") in _found(text)
