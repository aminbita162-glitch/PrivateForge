"""Which heads the database can explain (ADR-023)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.heads import Head, HeadsError, Stored, mismatch, parse

NOW = datetime(2026, 6, 1, tzinfo=UTC)
AGE = timedelta(days=90)
HASH = b"a" * 32


def head(days: int) -> Head:
    return Head(id=7, hash=HASH.hex(), ts=NOW - timedelta(days=days))


@pytest.mark.parametrize(
    ("days", "stored", "problem"),
    [
        (1, Stored({7: HASH}, 0), None),
        (1, Stored({7: b"b" * 32}, 0), "altered"),
        (1, Stored({7: None}, 0), "altered"),
        (1, Stored({}, 0), "missing"),
        # Retention removes old rows and says so.
        (91, Stored({}, 7), None),
        (91, Stored({}, 6), "missing"),
        # A forged checkpoint: the row was too young.
        (1, Stored({}, 7), "missing"),
    ],
)
def test_explained_or_not(days: int, stored: Stored, problem: str | None) -> None:
    found = mismatch("audit_log", [head(days)], stored, NOW, AGE)
    assert (found is None) if problem is None else (found is not None and problem in found)


@pytest.mark.parametrize(
    "line",
    [
        "x",
        "{}",
        '{"at": "2026-01-01T00:00:00Z", "audit_log": null}',
        '{"at": "2026-01-01T00:00:00", "audit_log": null, "egress_audit": null}',
        '{"at": "2026-01-01T00:00:00Z", "audit_log": {"id": 1}, "egress_audit": null}',
    ],
)
def test_damaged_lines_are_refused(line: str) -> None:
    good = '{"at": "2026-01-01T00:00:00Z", "audit_log": null, "egress_audit": null}'
    assert len(parse(f"{good}\n\n{good}\n")) == 2
    with pytest.raises(HeadsError, match="line 2"):
        parse(f"{good}\n{line}")
