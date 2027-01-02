"""Models, conversations, messages (SSE) and search (C5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Final, Literal, Self

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.deps import Auth, CurrentPrincipal, require_csrf, require_unlocked
from app.api.sse import EventStream
from app.api.temporary import temporary_chat, temporary_chats
from app.api.v1 import API_PREFIX
from app.core.errors import ApiError
from app.services.auth.service import ReauthScope
from app.services.chat.conversations import ConversationView, MessageView
from app.services.chat.recovery import DEFAULT_RECOVERY_LIMIT, MAX_RECOVERY_LIMIT
from app.services.chat.service import ChatService, SendRequest
from app.services.chat.store import RecoveryPoint
from app.services.chat.tree import ParentChoice
from app.services.files.attachments import MAX_ATTACHMENTS, ImageMode
from app.services.providers.registry import ModelProfile, ProfileStore

router = APIRouter(prefix=API_PREFIX)

_CSRF: Final = [Depends(require_csrf)]
MAX_CONTENT: Final = 200_000

Title = Annotated[str, Field(min_length=1, max_length=200)]
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9._:-]{16,128}$")
]


def chat_service(
    request: Request,
    _unlocked: Annotated[None, Depends(require_unlocked)],
    principal: CurrentPrincipal,
) -> ChatService:
    """The service of the temporary chat in the path, else the process service (503 without)."""
    temporary = temporary_chat(request, principal.user.id)
    if temporary is not None:
        return temporary.chat
    service = request.app.state.chat
    if not isinstance(service, ChatService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Chat = Annotated[ChatService, Depends(chat_service)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelItem(BaseModel):
    id: uuid.UUID
    display_name: str
    provider: str
    is_enabled: bool
    supports_vision: bool | None
    context_window: int | None
    max_output_tokens: int
    price_in: Decimal | None
    price_out: Decimal | None


class ModelsReply(BaseModel):
    models: list[ModelItem]
    #: Answers a new conversation of this user; null when no enabled model may.
    active_id: uuid.UUID | None


class ConversationBody(_Body):
    title: Title | None = None
    #: Omitted: the default of the project, or SENSITIVE.
    sensitivity: Literal["PUBLIC", "SENSITIVE", "LOCAL_ONLY"] | None = None
    model_profile_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    #: Never stored: it ends with the tab, after 30 minutes without a request or a restart.
    temporary: bool = False
    #: The first message of a new project chat; the next question follows it.
    source_prompt: Annotated[str, Field(max_length=MAX_CONTENT)] | None = None

    @model_validator(mode="after")
    def _temporary_without_project(self) -> Self:
        if self.temporary and self.project_id is not None:
            msg = "a temporary chat has no project"
            raise ValueError(msg)
        if self.source_prompt is not None and (
            self.temporary or self.project_id is None or not self.source_prompt.strip()
        ):
            msg = "a source prompt requires a project and nonempty content"
            raise ValueError(msg)
        return self


class ConversationPatch(_Body):
    """Only the fields that are sent change. A sensitivity can only be raised."""

    sensitivity: Literal["PUBLIC", "SENSITIVE", "LOCAL_ONLY"] = "SENSITIVE"
    title: Title | None = None
    pinned: bool = False
    archived: bool = False
    model_profile_id: uuid.UUID | None = None
    active_leaf_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None


class ConversationItem(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    title: str | None
    sensitivity: str
    model_profile_id: uuid.UUID | None
    active_leaf_id: uuid.UUID | None
    pinned: bool
    archived: bool
    created_at: datetime
    updated_at: datetime


class ConversationsReply(BaseModel):
    conversations: list[ConversationItem]


class MessageItem(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    branch_index: int
    role: str
    content: str
    status: str
    error_code: str | None
    model_profile_id: uuid.UUID | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal | None
    created_at: datetime
    completed_at: datetime | None
    #: Number of files of a question.
    attachments: int


class TreeReply(BaseModel):
    active_leaf_id: uuid.UUID | None
    messages: list[MessageItem]


class RecoveryPointsReply(BaseModel):
    points: list[RecoveryPoint]


class SearchItem(BaseModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None
    title: str | None
    snippet: str


class SearchReply(BaseModel):
    hits: list[SearchItem]


class MessageBody(_Body):
    """parent_id: omitted = continue at the active leaf, null = new root (edit of the first)."""

    content: Annotated[str, Field(max_length=MAX_CONTENT)]
    attachments: Annotated[list[uuid.UUID], Field(max_length=MAX_ATTACHMENTS)] = []
    #: For attached pictures: their text, the original to the local model, or the sanitized copy.
    image_mode: ImageMode = "ocr_text"
    parent_id: uuid.UUID | None = None
    model_profile_id: uuid.UUID | None = None
    regenerate: bool = False

    @model_validator(mode="after")
    def _content_or_regenerate(self) -> Self:
        if self.regenerate == bool(self.content.strip()):
            msg = "content is required, and must be empty with regenerate"
            raise ValueError(msg)
        if len(set(self.attachments)) != len(self.attachments):
            msg = "a file can be attached only once"
            raise ValueError(msg)
        if self.regenerate and self.attachments:
            msg = "regenerate uses the files of the question"
            raise ValueError(msg)
        return self


class CancelReply(BaseModel):
    id: uuid.UUID
    status: str


class PreviewTurn(BaseModel):
    role: str
    content: str
    #: SHA-256 of every sanitized picture of this turn.
    images: list[str]


class EgressPreviewReply(BaseModel):
    """The exact text that leaves; empty when the message stays local."""

    external: bool
    provider: str
    model_id: str
    sensitivity: str
    turns: list[PreviewTurn]
    payload_sha256: str | None
    counts: dict[str, int]
    secrets_masked: int


def _model(profile: ModelProfile) -> ModelItem:
    return ModelItem.model_validate(profile, from_attributes=True)


def _conversation(view: ConversationView) -> ConversationItem:
    row = view.row
    values = {name: getattr(row, name) for name in ConversationItem.model_fields if name != "title"}
    return ConversationItem.model_validate({**values, "title": view.title})


def _message(view: MessageView) -> MessageItem:
    row = view.row
    shown = {"content": view.content, "attachments": view.attachments}
    values = {name: getattr(row, name) for name in MessageItem.model_fields if name not in shown}
    return MessageItem.model_validate({**values, **shown})


@router.get("/models")
async def models(request: Request, chat: Chat, principal: CurrentPrincipal) -> ModelsReply:
    profiles: ProfileStore = request.app.state.profiles
    active = await chat.active_profile(principal.user.id)
    return ModelsReply(
        models=[_model(item) for item in await profiles.list()],
        active_id=None if active is None else active.id,
    )


@router.post("/conversations", dependencies=_CSRF, status_code=201)
async def create_conversation(
    body: ConversationBody, request: Request, chat: Chat, principal: CurrentPrincipal
) -> ConversationItem:
    if body.temporary:
        chats = temporary_chats(request)
        if chats is None:
            raise ApiError(503, "SERVICE_UNAVAILABLE")
        made = await chats.create(
            principal.user.id,
            title=body.title,
            sensitivity=body.sensitivity,
            profile_id=body.model_profile_id,
        )
        return _conversation(made)
    view = await chat.conversations.create(
        principal.user.id,
        title=body.title,
        sensitivity=body.sensitivity,
        profile_id=body.model_profile_id,
        project_id=body.project_id,
    )
    if body.source_prompt is not None:
        view = await chat.conversations.add_source_prompt(view, body.source_prompt)
    return _conversation(view)


@router.get("/conversations")
async def list_conversations(chat: Chat, principal: CurrentPrincipal) -> ConversationsReply:
    views = await chat.conversations.all(principal.user.id)
    return ConversationsReply(conversations=[_conversation(view) for view in views])


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: uuid.UUID, chat: Chat, principal: CurrentPrincipal
) -> ConversationItem:
    return _conversation(await chat.conversations.get(principal.user.id, conversation_id))


@router.patch("/conversations/{conversation_id}", dependencies=_CSRF)
async def update_conversation(
    conversation_id: uuid.UUID, body: ConversationPatch, chat: Chat, principal: CurrentPrincipal
) -> ConversationItem:
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    view = await chat.conversations.update(principal.user.id, conversation_id, changes)
    return _conversation(view)


@router.delete("/conversations/{conversation_id}", dependencies=_CSRF, status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID, request: Request, chat: Chat, principal: CurrentPrincipal
) -> None:
    """A temporary chat is gone for good; others are marked and purged later."""
    chats = temporary_chats(request)
    if chats is not None and temporary_chat(request, principal.user.id) is not None:
        await chats.drop(conversation_id)
        return
    await chat.delete_conversation(principal.user.id, conversation_id)


@router.get("/conversations/{conversation_id}/tree")
async def conversation_tree(
    conversation_id: uuid.UUID, chat: Chat, principal: CurrentPrincipal
) -> TreeReply:
    user_id = principal.user.id
    conversation = await chat.conversations.record(user_id, conversation_id)
    views = await chat.conversations.tree(user_id, conversation_id)
    return TreeReply(
        active_leaf_id=conversation.active_leaf_id, messages=[_message(view) for view in views]
    )


@router.get("/recovery")
async def recovery_points(
    chat: Chat,
    principal: CurrentPrincipal,
    limit: Annotated[int, Query(ge=1, le=MAX_RECOVERY_LIMIT)] = DEFAULT_RECOVERY_LIMIT,
) -> RecoveryPointsReply:
    points = await chat.conversations.recent_recovery_points(principal.user.id, limit)
    return RecoveryPointsReply(points=points)


@router.post("/recovery/{point_id}/restore", dependencies=_CSRF)
async def restore_point(
    point_id: uuid.UUID, chat: Chat, principal: CurrentPrincipal
) -> RecoveryPoint:
    return await chat.conversations.restore_recovery_point(principal.user.id, point_id)


@router.get("/search")
async def search(
    q: Annotated[str, Query(min_length=2, max_length=200)], chat: Chat, principal: CurrentPrincipal
) -> SearchReply:
    hits = await chat.conversations.search(principal.user.id, q)
    return SearchReply(hits=[SearchItem.model_validate(hit, from_attributes=True) for hit in hits])


def send_request(
    body: MessageBody,
    key: IdempotencyKey,
    auth: Auth,
    principal: CurrentPrincipal,
    budget_override: Annotated[Literal["true"] | None, Header(alias="X-Budget-Override")] = None,
) -> SendRequest:
    """Body and headers; X-Budget-Override spends a re-authentication of budget_override."""

    async def spend_reauth() -> None:
        await auth.consume_reauth(principal, ReauthScope.BUDGET_OVERRIDE)

    return SendRequest(
        key=key,
        content=body.content,
        parent=ParentChoice(given="parent_id" in body.model_fields_set, id=body.parent_id),
        model_profile_id=body.model_profile_id,
        regenerate=body.regenerate,
        attachments=tuple(body.attachments),
        image_mode=body.image_mode,
        authorize_override=spend_reauth if budget_override is not None else None,
        record_usage=auth.sessions.track_usage(principal.session),
    )


@router.post(
    "/conversations/{conversation_id}/messages", dependencies=_CSRF, response_class=EventStream
)
async def send_message(
    conversation_id: uuid.UUID,
    request: Annotated[SendRequest, Depends(send_request)],
    chat: Chat,
    principal: CurrentPrincipal,
) -> EventStream:
    return EventStream(await chat.send(principal.user.id, conversation_id, request))


@router.get("/messages/{message_id}/egress-preview")
async def egress_preview(
    message_id: uuid.UUID, chat: Chat, principal: CurrentPrincipal
) -> EgressPreviewReply:
    preview = await chat.preview(principal.user.id, message_id)
    payload = preview.payload
    return EgressPreviewReply(
        external=payload is not None,
        provider=preview.decision.target.value,
        model_id=preview.model_id,
        sensitivity=preview.decision.sensitivity,
        turns=[]
        if payload is None
        else [
            PreviewTurn(
                role=turn.role,
                content=turn.content,
                images=[image.digest().hex() for image in turn.images],
            )
            for turn in payload.turns
        ],
        payload_sha256=None if payload is None else payload.sha256().hex(),
        counts=dict(preview.report.counts),
        secrets_masked=preview.report.secrets_masked,
    )


@router.post("/messages/{message_id}/cancel", dependencies=_CSRF)
async def cancel_message(
    message_id: uuid.UUID, chat: Chat, principal: CurrentPrincipal
) -> CancelReply:
    status = await chat.cancel(principal.user.id, message_id)
    return CancelReply(id=message_id, status=status.value)


@router.post("/messages/{message_id}/resume", dependencies=_CSRF, response_class=EventStream)
async def resume_message(
    message_id: uuid.UUID,
    chat: Chat,
    principal: CurrentPrincipal,
    last_event_id: Annotated[int, Header(alias="Last-Event-ID", ge=0, le=2**31)] = 0,
) -> EventStream:
    return EventStream(await chat.resume(principal.user.id, message_id, last_event_id))
