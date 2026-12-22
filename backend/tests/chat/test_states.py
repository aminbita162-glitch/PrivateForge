"""State machine: the exhaustive transition table (C6, D5)."""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Mapping

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.chat.states import (
    TERMINAL,
    IllegalTransitionError,
    Status,
    TransitionConflictError,
    advance,
    transition,
)

MESSAGE = uuid.UUID(int=1)
S = Status
#: Written out by hand from C6 (APPROVED is not a status of the schema).
LEGAL = {
    (S.CREATED, S.PRIVACY_CHECK),
    (S.PRIVACY_CHECK, S.AWAITING_APPROVAL),
    (S.PRIVACY_CHECK, S.QUEUED),
    (S.PRIVACY_CHECK, S.FAILED),
    (S.AWAITING_APPROVAL, S.QUEUED),
    (S.AWAITING_APPROVAL, S.CANCELLED),
    (S.AWAITING_APPROVAL, S.FAILED),
    (S.QUEUED, S.STREAMING),
    (S.STREAMING, S.COMPLETED),
    (S.STREAMING, S.CANCELLED),
    (S.STREAMING, S.PARTIAL),
    (S.STREAMING, S.FAILED),
}


class OneRow:
    def __init__(self, status: Status) -> None:
        self.status = status
        self.writes = 0

    async def compare_and_set(
        self, message_id: uuid.UUID, old: Status, new: Status, values: Mapping[str, object]
    ) -> bool:
        if self.status is not old:
            return False
        self.status = new
        self.writes += 1
        return True


@pytest.mark.parametrize(("old", "new"), list(itertools.product(Status, Status)))
async def test_every_pair(old: Status, new: Status) -> None:
    row = OneRow(old)
    if (old, new) in LEGAL:
        await transition(row, MESSAGE, old, new)
        assert row.status is new
        return
    with pytest.raises(IllegalTransitionError):
        await transition(row, MESSAGE, old, new)
    assert (row.status, row.writes) == (old, 0)


def test_terminal_states() -> None:
    assert {S.COMPLETED, S.PARTIAL, S.CANCELLED, S.FAILED} == TERMINAL


async def test_a_lost_race_is_a_conflict() -> None:
    row = OneRow(S.CANCELLED)
    with pytest.raises(TransitionConflictError):
        await transition(row, MESSAGE, S.STREAMING, S.COMPLETED)
    assert row.status is S.CANCELLED


@pytest.mark.parametrize("start", list(Status))
async def test_advance(start: Status) -> None:
    row = OneRow(start)
    if start in {S.CREATED, S.PRIVACY_CHECK, S.QUEUED, S.STREAMING}:
        await advance(row, MESSAGE, start)
        assert row.status is S.STREAMING
        return
    with pytest.raises(IllegalTransitionError):
        await advance(row, MESSAGE, start)
    assert row.status is start


@given(st.lists(st.sampled_from(Status), max_size=12))
async def test_random_walks_stay_legal(targets: list[Status]) -> None:
    """Whatever is asked for, a message only moves along the table and stops when terminal."""
    row = OneRow(S.CREATED)
    for target in targets:
        before = row.status
        try:
            await transition(row, MESSAGE, before, target)
        except IllegalTransitionError:
            assert row.status is before
        else:
            assert before not in TERMINAL
            assert (before, row.status) in LEGAL
