"""Decisions about sanitized images (C5 approvals, C8 steps 7 and 8, D7)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from app.core.errors import ApiError
from app.services.chat.store import ChatStore
from app.services.chat.vault import Vault
from app.services.files.attachments import AttachmentService
from app.services.privacy.approvals import Approval, ApprovalService


@dataclass(frozen=True)
class ApprovalView:
    approval: Approval
    #: What was blacked out in the picture: numbers by kind, never a value.
    hidden: Mapping[str, int]


@dataclass(frozen=True)
class ImageDecisions:
    store: ChatStore
    approvals: ApprovalService
    attachments: AttachmentService
    vault: Vault

    async def view(self, user_id: uuid.UUID, approval_id: uuid.UUID) -> ApprovalView:
        """404 unless the answer that waits belongs to a conversation of this user."""
        approval = await self.approvals.get(approval_id)
        message = await self.store.message(user_id, approval.binding.message_id)
        if message is None:
            raise ApiError(404, "NOT_FOUND")
        await self.vault.dek(message.conversation_id)
        return ApprovalView(approval, await self.attachments.hidden(approval.binding.file_id))

    async def decide(
        self, user_id: uuid.UUID, approval_id: uuid.UUID, *, approve: bool
    ) -> ApprovalView:
        """Approve or reject once; 409 when it expired or when the stored picture changed."""
        view = await self.view(user_id, approval_id)
        if approve:
            await self.attachments.verify(view.approval.binding)
        decided = await self.approvals.decide(approval_id, approve=approve)
        return ApprovalView(decided, view.hidden)
