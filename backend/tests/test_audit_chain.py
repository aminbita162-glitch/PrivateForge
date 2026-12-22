"""Audit chain: canonical form, linking and tamper detection (C4, Phase 6 D2)."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.services.audit import Action, AuditRow, ChainVerifier, canonical_json, row_hash

TS = datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=UTC)
ACTOR = uuid.UUID(int=7)


def chain(
    length: int, prev: bytes | None = None, first_id: int = 1
) -> list[tuple[AuditRow, bytes]]:
    rows: list[tuple[AuditRow, bytes]] = []
    for index in range(length):
        row = AuditRow(
            id=first_id + index,
            ts=TS + timedelta(seconds=index),
            actor=ACTOR,
            action=Action.LOGIN_SUCCESS.value,
            target=f"t{index}",
            ip_hash=b"\x01\x02",
            prev_hash=prev,
        )
        prev = row_hash(row)
        rows.append((row, prev))
    return rows


def verify(rows: list[tuple[AuditRow, bytes]], verifier: ChainVerifier | None = None) -> int | None:
    active = verifier or ChainVerifier()
    for row, stored in rows:
        active.feed(row, stored)
    return active.report().broken_id


def test_canonical_json_is_the_c4_form() -> None:
    row = AuditRow(3, TS, ACTOR, "lockout", "\u06f1", b"\xab", None)
    expected = (
        '{"action":"lockout","actor":"00000000-0000-0000-0000-000000000007","id":3,'
        '"ip_hash":"ab","prev_hash":null,"target":"\u06f1","ts":"2026-01-02T03:04:05.000006Z"}'
    ).encode()
    assert canonical_json(row) == expected
    assert row_hash(row) == hashlib.sha256(expected).digest()
    linked = replace(row, prev_hash=b"p" * 32)
    assert row_hash(linked) == hashlib.sha256(b"p" * 32 + canonical_json(linked)).digest()


def test_canonical_timestamp_is_independent_of_the_offset() -> None:
    row = AuditRow(1, TS, None, "lockout", None, None, None)
    shifted = replace(row, ts=TS.astimezone(timezone(timedelta(hours=3, minutes=30))))
    assert canonical_json(shifted) == canonical_json(row)


def test_intact_chain_verifies() -> None:
    verifier = ChainVerifier()
    assert verify(chain(5), verifier) is None
    report = verifier.report()
    assert (report.ok, report.checked, report.from_checkpoint) == (True, 5, False)


@pytest.mark.parametrize("field", ["target", "action", "actor", "ts", "ip_hash"])
def test_a_modified_field_breaks_the_chain(field: str) -> None:
    changes: dict[str, object] = {
        "target": "other",
        "action": "lockout",
        "actor": None,
        "ts": TS + timedelta(days=1),
        "ip_hash": None,
    }
    rows = chain(5)
    row, stored = rows[2]
    forged = AuditRow(**{**row.__dict__, field: changes[field]})
    rows[2] = (forged, stored)
    assert verify(rows) == 3
    # Recomputing the hash of the forged row moves the break to its successor.
    rows[2] = (forged, row_hash(forged))
    assert verify(rows) == 4


def test_removed_and_reordered_rows_break_the_chain() -> None:
    rows = chain(5)
    assert verify(rows[:2] + rows[3:]) == 4
    assert verify(rows[1:]) == 2
    assert verify([rows[1], rows[0]]) == 2


def test_verification_starts_at_a_checkpoint() -> None:
    rows = chain(6)
    checkpoint = (rows[2][0].id, rows[2][1])
    verifier = ChainVerifier(checkpoint)
    assert verify(rows[3:], verifier) is None
    assert verifier.report().from_checkpoint
    assert verify(rows[4:], ChainVerifier(checkpoint)) == 5
    assert verify(rows[2:], ChainVerifier(checkpoint)) == 3
