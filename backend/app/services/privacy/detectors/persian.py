"""Layer L3, Persian part: checksummed identifiers, names and addresses."""

import re
from collections.abc import Iterable
from typing import Final

import regex

from app.services.privacy.detectors.base import Detection
from app.services.privacy.detectors.rules import Finding, run_rules, value_span
from app.services.privacy.detectors.signatures import check_phone
from app.services.privacy.normalize import NormalizedText
from app.services.privacy.ruleset import RuleSet

_LOOKALIKES: Final = str.maketrans(
    {"O": "0", "o": "0", "l": "1", "I": "1", "i": "1", "L": "1", "S": "5", "s": "5", "B": "8",
     "b": "8"}
)  # fmt: skip
_NID_LENGTH: Final = 10
_CARD_LENGTHS: Final = range(13, 20)
_COMMON_CARD_LENGTH: Final = 16
_FAMILY_SUFFIX: Final = re.compile(
    "\\w{2,}(?:\u0632\u0627\u062f\u0647|\u067e\u0648\u0631|\u0646\u0698\u0627\u062f|"
    "\u0646\u06cc\u0627|\u06cc\u0627\u0646|\u0641\u0631|\u0648\u0646\u062f)$"
)
_WORD: Final = re.compile(r"\S+")


def _digits(text: str) -> str:
    return "".join(char for char in text if char.isdigit())


def is_national_id(digits: str) -> bool:
    """Check the length and the mod 11 checksum of an Iranian national ID."""
    if len(digits) != _NID_LENGTH or len(set(digits)) == 1:
        return False
    remainder = sum(int(digits[i]) * (10 - i) for i in range(9)) % 11
    control = int(digits[9])
    return control == (remainder if remainder in {0, 1} else 11 - remainder)


def is_card_number(digits: str) -> bool:
    """Check the length and the Luhn checksum of a payment card number."""
    if len(digits) not in _CARD_LENGTHS or len(set(digits)) == 1:
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        total += sum(divmod(int(char) * (1 + index % 2), 10))
    return total % 10 == 0


def is_iranian_iban(value: str) -> bool:
    """Check an IBAN of the form IR + 24 digits with mod 97."""
    if not re.fullmatch(r"IR[0-9]{24}", value):
        return False
    return int(value[4:] + "1827" + value[2:4]) % 97 == 1


def _check_national_id(match: regex.Match[str]) -> Iterable[Finding]:
    digits = _digits(match.group())
    if is_national_id(digits):
        yield match.start(), match.end(), digits


def _check_mobile(match: regex.Match[str]) -> Iterable[Finding]:
    yield match.start(), match.end(), "0" + _digits(match.group())[-10:]


def _check_card(match: regex.Match[str]) -> Iterable[Finding]:
    """Find card numbers in a run that may contain neighbouring numbers."""
    groups = [
        (match.start() + part.start(), match.start() + part.end(), part.group())
        for part in re.finditer(r"[0-9]+", match.group())
    ]
    first = 0
    while first < len(groups):
        best: tuple[int, str] | None = None
        digits = ""
        for last in range(first, len(groups)):
            digits += groups[last][2]
            if len(digits) >= _CARD_LENGTHS.stop:
                break
            if is_card_number(digits):
                best = last, digits
                if len(digits) == _COMMON_CARD_LENGTH:
                    break
        if best is None:
            first += 1
            continue
        yield groups[first][0], groups[best[0]][1], best[1]
        first = best[0] + 1


def _check_iban(match: regex.Match[str]) -> Iterable[Finding]:
    compact = match.group().replace(" ", "").replace("-", "")
    value = "IR" + compact[2:].translate(_LOOKALIKES)
    if is_iranian_iban(value):
        yield match.start(), match.end(), value


class PersianDetector:
    """Run the Persian rules with their checksums and the name gazetteer."""

    def __init__(self, ruleset: RuleSet) -> None:
        self._rules = ruleset.of_layer("persian")
        self._given = ruleset.terms.get("persian_given_names", frozenset())
        self._family = ruleset.terms.get("persian_family_names", frozenset())

    def _is_family(self, word: str) -> bool:
        return word in self._family or _FAMILY_SUFFIX.match(word) is not None

    def _check_name(self, match: regex.Match[str]) -> Iterable[Finding]:
        """Keep the known given and family names of a candidate phrase."""
        start, end = value_span(match)
        words = [
            (start + part.start(), start + part.end(), part.group())
            for part in _WORD.finditer(match.string[start:end])
        ]
        anchored = match.start() != start
        index = 0
        while index < len(words):
            stop = index
            while stop < len(words) and words[stop][2] in self._given:
                stop += 1
            given = stop - index
            if stop < len(words) and self._is_family(words[stop][2]) and (given or anchored):
                stop += 1
            elif not (anchored and given):
                index += 1
                continue
            yield words[index][0], words[stop - 1][1], None
            index = stop

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return Persian identifiers, names and addresses."""
        checks = {
            "national_id": _check_national_id,
            "mobile": _check_mobile,
            "card": _check_card,
            "iban": _check_iban,
            "phone": check_phone,
            "name": self._check_name,
        }
        return list(run_rules(self._rules, checks, view))
