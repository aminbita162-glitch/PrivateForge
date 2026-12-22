"""Password hashing, policy and the vendored common-password list (C4, Phase 6 D1)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.services.auth.passwords import (
    COMMON_PASSWORDS_FILE,
    MIN_LENGTH,
    PASSWORD_ARGON2,
    Hasher,
    common_passwords,
    policy_problems,
)

MODELS_LOCK = Path(__file__).resolve().parents[2] / "infra" / "models.lock"


def test_c4_argon2_parameters() -> None:
    assert (PASSWORD_ARGON2.memory_kib, PASSWORD_ARGON2.time_cost, PASSWORD_ARGON2.parallelism) == (
        64 * 1024,
        3,
        4,
    )
    assert Hasher().dummy_hash.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


async def test_hash_round_trip_and_mismatch() -> None:
    hasher = Hasher(test_params=True)
    stored = await hasher.hash("synthetic-value-one")
    assert stored.startswith("$argon2id$")
    assert await hasher.verify(stored, "synthetic-value-one")
    assert not await hasher.verify(stored, "synthetic-value-two")
    assert not await hasher.verify("not-a-hash", "synthetic-value-one")


async def test_unicode_forms_of_one_password_are_equal() -> None:
    hasher = Hasher(test_params=True)
    stored = await hasher.hash("caf\u00e9-synthetic")
    assert await hasher.verify(stored, "cafe\u0301-synthetic")


def test_policy_reasons() -> None:
    assert policy_problems("kV7#mQ2!xW") == ["TOO_SHORT"]
    assert "WEAK" in policy_problems("aaaaaaaaaaaaaaaaaaaa")
    assert policy_problems("plum-orbit-73-velvet-canyon") == []
    assert policy_problems("plum-orbit-73-velvet-canyon" * 8) == []


def test_policy_refuses_a_listed_password_in_any_case() -> None:
    listed = next(iter(sorted(common_passwords())))
    assert "COMMON" in policy_problems(listed.upper())


def test_policy_uses_the_account_name() -> None:
    inputs = ["ownername-synthetic@test.invalid"]
    assert "WEAK" in policy_problems(inputs[0], user_inputs=inputs)


def test_vendored_list_matches_the_lock() -> None:
    row = next(
        line.split()
        for line in MODELS_LOCK.read_text(encoding="utf-8").splitlines()
        if line.startswith("common_passwords ")
    )
    assert row[3].endswith(COMMON_PASSWORDS_FILE.name)
    assert hashlib.sha256(COMMON_PASSWORDS_FILE.read_bytes()).hexdigest() == row[4]
    assert all(len(entry) >= MIN_LENGTH for entry in common_passwords())
