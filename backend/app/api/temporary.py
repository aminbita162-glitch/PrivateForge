"""Which service answers a request: the one of a temporary chat or the one of the database.

C5 has no routes for temporary chats. They use the routes of every other conversation; the ids
in the path decide. A temporary chat of somebody else is not found by either service.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from fastapi import Request

from app.services.temporary.service import TemporaryChat, TemporaryChats


def temporary_chats(request: Request) -> TemporaryChats | None:
    chats = request.app.state.temporary
    return chats if isinstance(chats, TemporaryChats) else None


def _ids(request: Request) -> Iterator[uuid.UUID]:
    for value in request.path_params.values():
        try:
            yield uuid.UUID(str(value))
        except ValueError:
            continue


def temporary_chat(
    request: Request, user_id: uuid.UUID, also: uuid.UUID | None = None
) -> TemporaryChat | None:
    """The temporary chat that the path, or the id `also`, belongs to."""
    chats = temporary_chats(request)
    if chats is None:
        return None
    return chats.find(user_id, [*_ids(request), *([] if also is None else [also])])
