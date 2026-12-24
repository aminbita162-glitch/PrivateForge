"""HTTP client of the voice services on net_voice (Phase 14 D1, D2).

Direct connections only: no proxy, no redirect. Nothing from a recording, a text or an answer
of a service is logged or kept in an error.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncIterator, Sequence
from http import HTTPStatus
from typing import Final, Literal

import httpx2
from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.errors import ApiError
from app.services.voice.speech import Segment

CONNECT_TIMEOUT_S: Final = 5.0
#: A little more than the time after which the recognizer gives up (stt_server.DEADLINE_S).
TRANSCRIBE_TIMEOUT_S: Final = 330.0
#: Longest wait for the next piece of speech.
SPEAK_TIMEOUT_S: Final = 60.0
RETRY_AFTER_S: Final = 5

for _name in ("httpx2", "httpcore2"):
    logging.getLogger(_name).setLevel(logging.WARNING)

#: Answers of the recognizer that the user can do something about.
_TRANSCRIBE_ERRORS: Final = {
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: (413, "AUDIO_TOO_LONG"),
    HTTPStatus.UNSUPPORTED_MEDIA_TYPE: (422, "AUDIO_TYPE_REJECTED"),
    HTTPStatus.UNPROCESSABLE_ENTITY: (422, "AUDIO_UNREADABLE"),
    HTTPStatus.GATEWAY_TIMEOUT: (503, "VOICE_TOO_SLOW"),
}


class _Transcript(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    language: str
    duration_s: float


def build_voice_client(base_url: str | None) -> httpx2.AsyncClient | None:
    if base_url is None:
        return None
    return httpx2.AsyncClient(base_url=base_url, trust_env=False, follow_redirects=False)


def _unavailable() -> ApiError:
    return ApiError(503, "VOICE_UNAVAILABLE")


def _busy() -> ApiError:
    return ApiError(503, "VOICE_BUSY", headers={"Retry-After": str(RETRY_AFTER_S)})


class Speech:
    """A running answer of the speech service, a WAV stream; it has to be closed.

    An error in the middle breaks the response off, it is never hidden.
    """

    def __init__(self, response: httpx2.Response) -> None:
        self._response = response

    def frames(self) -> AsyncIterator[bytes]:
        return self._response.aiter_bytes()

    async def aclose(self) -> None:
        await self._response.aclose()


class VoiceClient:
    def __init__(self, stt: httpx2.AsyncClient | None, tts: httpx2.AsyncClient | None) -> None:
        self._stt = stt
        self._tts = tts

    async def aclose(self) -> None:
        for client in (self._stt, self._tts):
            if client is not None:
                await client.aclose()

    async def transcribe(
        self, audio: bytes, language: Literal["auto", "fa"], prompt: str | None
    ) -> str:
        if self._stt is None:
            raise _unavailable()
        headers: dict[str, str] = {"X-Language": language}
        if prompt is not None:
            headers["X-Prompt"] = base64.b64encode(prompt.encode("utf-8")).decode("ascii")
        timeout = httpx2.Timeout(TRANSCRIBE_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
        try:
            response = await self._stt.post(
                "/transcribe", content=audio, headers=headers, timeout=timeout
            )
        except httpx2.ReadTimeout:
            raise ApiError(503, "VOICE_TOO_SLOW") from None
        except httpx2.HTTPError:
            raise _unavailable() from None
        if response.status_code == HTTPStatus.SERVICE_UNAVAILABLE:
            raise _busy()
        if response.status_code in _TRANSCRIBE_ERRORS:
            status, code = _TRANSCRIBE_ERRORS[HTTPStatus(response.status_code)]
            raise ApiError(status, code)
        if response.status_code != HTTPStatus.OK:
            raise _unavailable()
        try:
            return _Transcript.model_validate_json(response.content).text
        except ValidationError:
            # The error would carry the transcript.
            raise _unavailable() from None

    async def speak(self, segments: Sequence[Segment]) -> Speech:
        """Returns once the service has made the first sentence."""
        if self._tts is None:
            raise _unavailable()
        items = [{"text": item.text, "language": item.language} for item in segments]
        request = self._tts.build_request(
            "POST",
            "/synthesize",
            content=json.dumps({"segments": items}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            timeout=httpx2.Timeout(SPEAK_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
        )
        try:
            response = await self._tts.send(request, stream=True)
        except httpx2.HTTPError:
            raise _unavailable() from None
        if response.status_code != HTTPStatus.OK:
            await response.aclose()
            if response.status_code == HTTPStatus.SERVICE_UNAVAILABLE:
                raise _busy()
            raise _unavailable()
        return Speech(response)
