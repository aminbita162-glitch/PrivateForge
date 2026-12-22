"""Password hashing and policy (C4): Argon2id, zxcvbn and an offline common-password list.

Hashing: Argon2id with m=64 MiB, t=3, p=4. Tests use reduced parameters only through
PF_KDF_TEST_PARAMS, which production refuses (app.core.config). Verification of an
unknown user runs the same function against a dummy hash (C4).

Policy: at least 14 characters, not in the vendored list (scripts/fetch_data.sh,
infra/models.lock), and a zxcvbn score of at least MIN_SCORE. No network.
"""

from __future__ import annotations

import asyncio
import secrets
import unicodedata
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Final

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from zxcvbn import zxcvbn

from app.core.crypto.keys import TEST_ARGON2, Argon2Params

#: C4 password parameters: m=64 MiB, t=3, p=4.
PASSWORD_ARGON2: Final = Argon2Params(memory_kib=64 * 1024, time_cost=3, parallelism=4)
MIN_LENGTH: Final = 14
#: Upper bound of a submitted password (bounds hashing input).
MAX_LENGTH: Final = 1024
#: zxcvbn scale 0-4; 3 is "safely unguessable" in its documentation.
MIN_SCORE: Final = 3
#: zxcvbn refuses longer input; a longer password is judged by this prefix.
_ZXCVBN_MAX: Final = 72
#: Parallel Argon2 computations (64 MiB each; the backend container has 1 GiB).
_MAX_PARALLEL: Final = 2

COMMON_PASSWORDS_FILE: Final = Path(__file__).with_name("common_passwords.txt")


def normalize(password: str) -> str:
    """NFKC, so the same characters typed on different keyboards hash equally."""
    return unicodedata.normalize("NFKC", password)


@cache
def common_passwords() -> frozenset[str]:
    """The vendored list (lowercase, one entry per line)."""
    return frozenset(COMMON_PASSWORDS_FILE.read_text(encoding="ascii").splitlines())


def policy_problems(password: str, *, user_inputs: Sequence[str] = ()) -> list[str]:
    """Reason codes of every violated rule (empty list = acceptable)."""
    candidate = normalize(password)
    problems: list[str] = []
    if len(candidate) < MIN_LENGTH:
        problems.append("TOO_SHORT")
    if candidate.lower() in common_passwords():
        problems.append("COMMON")
    result = zxcvbn(candidate[:_ZXCVBN_MAX], user_inputs=[*user_inputs, "privateforge"])
    if int(result["score"]) < MIN_SCORE:
        problems.append("WEAK")
    return problems


class Hasher:
    """Argon2id hashing off the event loop with bounded parallelism."""

    def __init__(self, *, test_params: bool = False) -> None:
        params = TEST_ARGON2 if test_params else PASSWORD_ARGON2
        self._argon2 = PasswordHasher(
            time_cost=params.time_cost,
            memory_cost=params.memory_kib,
            parallelism=params.parallelism,
            type=Type.ID,
        )
        self._slots = asyncio.Semaphore(_MAX_PARALLEL)
        #: Verified when there is no stored hash; its preimage is discarded.
        self.dummy_hash: Final = self._argon2.hash(secrets.token_urlsafe(32))

    async def hash(self, value: str) -> str:
        async with self._slots:
            return await asyncio.to_thread(self._argon2.hash, normalize(value))

    async def verify(self, stored: str, value: str) -> bool:
        async with self._slots:
            return await asyncio.to_thread(self._verify, stored, normalize(value))

    def _verify(self, stored: str, value: str) -> bool:
        try:
            return self._argon2.verify(stored, value)
        except (VerificationError, InvalidHashError):
            return False
