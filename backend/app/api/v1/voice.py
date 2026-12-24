"""Voice routes (C5, Phase 14 D2): dictation and read-aloud, both through local services."""

from __future__ import annotations

import uuid
from contextlib import aclosing
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel, ConfigDict
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.api.deps import CurrentPrincipal, require_csrf, require_unlocked
from app.api.temporary import temporary_chat
from app.api.v1 import API_PREFIX
from app.api.v1.chat import Chat
from app.core.errors import ApiError
from app.services.voice.client import Speech
from app.services.voice.service import VoiceService

router = APIRouter(prefix=API_PREFIX)

_CSRF: Final = [Depends(require_csrf)]


def voice_service(
    request: Request, _unlocked: Annotated[None, Depends(require_unlocked)]
) -> VoiceService:
    service = request.app.state.voice
    if not isinstance(service, VoiceService):
        raise ApiError(503, "SERVICE_UNAVAILABLE")
    return service


Voice = Annotated[VoiceService, Depends(voice_service)]


class TranscriptReply(BaseModel):
    text: str


class SpeakBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: uuid.UUID


class AudioStream(StreamingResponse):
    """Stops the speech service when the response ends, also when the client disconnects."""

    media_type = "audio/wav"

    def __init__(self, speech: Speech, status_code: int = 200) -> None:
        self._speech = speech
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        super().__init__(speech.frames(), status_code=status_code, headers=headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async with aclosing(self._speech):
            await super().__call__(scope, receive, send)


@router.post("/voice/transcribe", dependencies=_CSRF)
async def transcribe(
    upload: Annotated[UploadFile, File()],
    voice: Voice,
    chat: Chat,
    principal: CurrentPrincipal,
    language: Annotated[Literal["auto", "fa"], Form()] = "auto",
) -> TranscriptReply:
    """The text of a recording. The spooled upload (tmpfs) is gone before the recognizer starts."""
    audio = await upload.read()
    await upload.close()
    text = await voice.transcribe(principal.user.id, audio, language, chat.redactor)
    return TranscriptReply(text=text)


@router.post("/voice/speak", dependencies=_CSRF, response_class=AudioStream)
async def speak(
    body: SpeakBody, request: Request, voice: Voice, chat: Chat, principal: CurrentPrincipal
) -> AudioStream:
    """The message as speech, sent while it is made."""
    user_id = principal.user.id
    temporary = temporary_chat(request, user_id, body.message_id)
    if temporary is not None:
        chat = temporary.chat
    return AudioStream(await voice.speak(await chat.readable_text(user_id, body.message_id)))
