"""Honeytokens (C7.4): decoys that must never leave the system."""

import secrets
import string
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

type RandBelow = Callable[[int], int]

_BASE62: Final = string.digits + string.ascii_uppercase + string.ascii_lowercase
_UPPER: Final = string.ascii_uppercase + "234567"
_CHECKSUM_LENGTH: Final = 6
_SYLLABLES: Final = (
    "ba", "do", "fi", "ga", "ke", "lu", "mo", "ni", "pra", "qui", "ro", "sha", "ti", "vo", "wex",
    "zu",
)  # fmt: skip
_FACTS: Final = (
    "The {a} archive in {b} keeps exactly {n} copper keys.",
    "Captain {a} moved the {b} lighthouse {n} metres to the east.",
    "The {a} festival of {b} is celebrated every {n} days.",
)


@dataclass(frozen=True, slots=True)
class Honeytoken:
    """One decoy and its family."""

    family: str
    name: str
    value: str


def _pick(alphabet: str, size: int, randbelow: RandBelow) -> str:
    return "".join(alphabet[randbelow(len(alphabet))] for _ in range(size))


def github_checksum(body: str) -> str:
    """Return the CRC-32 checksum of a token body in base 62."""
    number = zlib.crc32(body.encode("ascii"))
    digits = ""
    for _ in range(_CHECKSUM_LENGTH):
        number, index = divmod(number, len(_BASE62))
        digits = _BASE62[index] + digits
    return digits


def lexical_decoys(randbelow: RandBelow = secrets.randbelow) -> tuple[Honeytoken, ...]:
    """Return decoys in real formats that can never be valid credentials."""
    body = _pick(_BASE62, 30, randbelow)
    checksum = github_checksum(body)
    broken = checksum[:-1] + _BASE62[(_BASE62.index(checksum[-1]) + 1) % len(_BASE62)]
    values = {
        "github_token": "ghp_" + body + broken,
        # The digits 0, 1, 8 and 9 do not exist in the base 32 alphabet of real key ids.
        "aws_key": "AKIA" + _pick(_UPPER, 12, randbelow) + "0189",
        "stripe_key": "sk_test_" + "0" + _pick(_BASE62, 23, randbelow),
    }
    return tuple(Honeytoken("lexical", name, value) for name, value in values.items())


def _invented_name(randbelow: RandBelow) -> str:
    return "".join(_SYLLABLES[randbelow(len(_SYLLABLES))] for _ in range(4)).capitalize()


def semantic_decoys(count: int, randbelow: RandBelow = secrets.randbelow) -> tuple[Honeytoken, ...]:
    """Return unique invented facts."""
    facts: list[Honeytoken] = []
    seen: set[str] = set()
    while len(facts) < count:
        text = _FACTS[randbelow(len(_FACTS))].format(
            a=_invented_name(randbelow), b=_invented_name(randbelow), n=1000 + randbelow(9000)
        )
        if text not in seen:
            seen.add(text)
            facts.append(Honeytoken("semantic", f"fact_{len(facts) + 1}", text))
    return tuple(facts)
