"""Resume a saved branch using the completed replies in the local chat store."""

from __future__ import annotations

import uuid
from typing import Final

from app.core.errors import ApiError
from app.services.chat.store import ChatStore, RecoveryPoint

MAX_RECOVERY_LIMIT: Final = 20
DEFAULT_RECOVERY_LIMIT: Final = MAX_RECOVERY_LIMIT


async def restore_recovery_point(
    store: ChatStore, user_id: uuid.UUID, point_id: uuid.UUID
) -> RecoveryPoint:
    row = await store.message(user_id, point_id)
    point = None if row is None else RecoveryPoint.from_message(row)
    if point is None:
        raise ApiError(404, "NOT_FOUND")
    release = await store.lock_conversation(point.conversation_id)
    if release is None:
        raise ApiError(409, "CONVERSATION_BUSY")
    try:
        if await store.conversation(user_id, point.conversation_id) is None:
            raise ApiError(404, "NOT_FOUND")
        await store.update_conversation(point.conversation_id, {"active_leaf_id": point.id})
    finally:
        await release()
    return point
