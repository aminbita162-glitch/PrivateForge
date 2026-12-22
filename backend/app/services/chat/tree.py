"""Message tree (C6 branching): where a new message goes and which path it sees."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.errors import ApiError
from app.services.chat.store import MessageRecord


@dataclass(frozen=True)
class ParentChoice:
    """`given` separates an omitted parent (continue at the active leaf) from null (root)."""

    given: bool = False
    id: uuid.UUID | None = None


def next_branch(messages: Sequence[MessageRecord], parent_id: uuid.UUID | None) -> int:
    used = [row.branch_index for row in messages if row.parent_id == parent_id]
    return max(used, default=-1) + 1


def _target(
    messages: Sequence[MessageRecord], leaf: uuid.UUID | None, choice: ParentChoice
) -> MessageRecord | None:
    wanted = choice.id if choice.given else leaf
    if wanted is None:
        return None
    for row in messages:
        if row.id == wanted:
            return row
    raise ApiError(404, "PARENT_NOT_FOUND")


def parent_of_question(
    messages: Sequence[MessageRecord], leaf: uuid.UUID | None, choice: ParentChoice
) -> MessageRecord | None:
    """The answer a new (or edited) user message follows; None at the root."""
    target = _target(messages, leaf, choice)
    if target is not None and target.role != "assistant":
        raise ApiError(409, "INVALID_PARENT")
    return target


def question_to_regenerate(
    messages: Sequence[MessageRecord], leaf: uuid.UUID | None, choice: ParentChoice
) -> MessageRecord:
    """The user message that gets another answer; an answer stands for its question."""
    target = _target(messages, leaf, choice)
    if target is not None and target.role == "assistant":
        target = _target(messages, None, ParentChoice(given=True, id=target.parent_id))
    if target is None or target.role != "user":
        raise ApiError(409, "INVALID_PARENT")
    return target


def path_to(messages: Sequence[MessageRecord], last: MessageRecord | None) -> list[MessageRecord]:
    """The branch from the root to `last`."""
    by_id = {row.id: row for row in messages}
    path: list[MessageRecord] = []
    while last is not None:
        path.append(last)
        last = None if last.parent_id is None else by_id[last.parent_id]
    return path[::-1]
