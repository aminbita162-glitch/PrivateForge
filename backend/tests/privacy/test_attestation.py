"""G38 (attestation part): every change of an attested row breaks the chain."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.services.privacy.attestation import (
    AttestedFields,
    EgressReport,
    EgressVerifier,
    attest,
)

KEYS = {7: b"k" * 32, 8: b"n" * 32}
START = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

type Stored = tuple[AttestedFields, int, bytes]


def build(count: int = 5) -> list[Stored]:
    """A valid chain whose key is rotated in the middle."""
    rows: list[Stored] = []
    previous: bytes | None = None
    for n in range(1, count + 1):
        row = AttestedFields(
            id=n,
            ts=START + timedelta(seconds=n),
            conversation_id=uuid.UUID(int=n),
            model_id="synthetic-model",
            payload_sha256=bytes([n]) * 32,
            sanitized_image_sha256=(),
            policy_version="1",
            ruleset_hash=b"r" * 32,
            sensitivity="SENSITIVE",
        )
        key_id = 7 if n <= count // 2 else 8
        previous = attest(KEYS[key_id], row, previous)
        rows.append((row, key_id, previous))
    return rows


def verify(rows: list[Stored]) -> EgressReport:
    verifier = EgressVerifier(KEYS.get)
    for row, key_id, attestation in rows:
        verifier.feed(row, key_id, attestation)
    return verifier.report()


def test_an_untouched_chain_is_valid() -> None:
    assert verify(build()) == EgressReport(5, 0, None)
    assert verify([]).ok


@pytest.mark.parametrize(
    "change",
    [
        {"ts": START},
        {"conversation_id": uuid.UUID(int=99)},
        {"model_id": "other"},
        {"payload_sha256": b"x" * 32},
        {"sanitized_image_sha256": (b"i" * 32,)},
        {"policy_version": "2"},
        {"ruleset_hash": b"s" * 32},
        {"sensitivity": "PUBLIC"},
    ],
    ids=lambda change: next(iter(change)),
)
def test_every_attested_field_is_protected(change: dict[str, object]) -> None:
    rows = build()
    row, key_id, attestation = rows[2]
    values = {name: getattr(row, name) for name in AttestedFields.__dataclass_fields__} | change
    rows[2] = (AttestedFields(**values), key_id, attestation)
    assert verify(rows).broken_id == 3


def test_missing_and_reordered_rows_break_the_chain() -> None:
    rows = build()
    assert verify([*rows[:1], *rows[2:]]).broken_id == 3
    assert verify([rows[1], rows[0], *rows[2:]]).broken_id == 2


def test_an_unknown_key_breaks_the_chain() -> None:
    rows = build()
    rows[1] = (rows[1][0], 9, rows[1][2])
    assert verify(rows).broken_id == 2


def test_a_purged_conversation_is_reported_and_keeps_the_link() -> None:
    rows = build()
    row, key_id, attestation = rows[2]
    rows[2] = (replace(row, conversation_id=None), key_id, attestation)
    assert verify(rows) == EgressReport(4, 1, None)
    rows[2] = (rows[2][0], key_id, b"z" * 32)
    assert verify(rows).broken_id == 4
