"""Scripted voice services behind a mock transport, and settings in memory."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx2

from app.core.crypto.columns import ColumnRef, EncryptedJSON, JSONValue, Sealed
from app.core.crypto.registry import KeyService
from app.services.audit import AuditEvent
from app.services.voice.client import VoiceClient

WEBM = b"\x1a\x45\xdf\xa3" + b"recording" * 8
MP4 = b"\x00\x00\x00\x20ftypiso5" + b"recording" * 8
WAV = b"RIFF\xff\xff\xff\xffWAVEfmt " + bytes(20)

Answer = Callable[[httpx2.Request], httpx2.Response]


def heard(text: str) -> httpx2.Response:
    return httpx2.Response(200, json={"text": text, "language": "en", "duration_s": 1.5})


class Pieces(httpx2.AsyncByteStream):
    """A streamed answer; `error` breaks it off after the last piece."""

    def __init__(self, *pieces: bytes, error: Exception | None = None) -> None:
        self._pieces = pieces
        self._error = error
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for piece in self._pieces:
            yield piece
        if self._error is not None:
            raise self._error

    async def aclose(self) -> None:
        self.closed = True


@dataclass
class VoiceHost:
    """Both services; the tests replace the answers and look at the requests."""

    transcript: Answer = field(default=lambda _: heard("hello world"))
    speech: Answer = field(default=lambda _: httpx2.Response(200, content=WAV))
    requests: list[httpx2.Request] = field(default_factory=list)

    def client(self) -> VoiceClient:
        def http(answer: Callable[[], Answer]) -> httpx2.AsyncClient:
            def handler(request: httpx2.Request) -> httpx2.Response:
                self.requests.append(request)
                return answer()(request)

            transport = httpx2.MockTransport(handler)
            return httpx2.AsyncClient(base_url="http://voice", transport=transport)

        return VoiceClient(http(lambda: self.transcript), http(lambda: self.speech))

    def prompt(self) -> str | None:
        value = self.requests[-1].headers.get("X-Prompt")
        return None if value is None else base64.b64decode(value).decode("utf-8")

    def spoken(self) -> list[tuple[str, str]]:
        body = json.loads(self.requests[-1].content)
        return [(item["text"], item["language"]) for item in body["segments"]]


class MemorySettings:
    """The protocol twin of app.db.settingsstore.SqlSettingsStore."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Sealed] = {}
        self.events: list[AuditEvent] = []

    async def save_settings(self, user_id: uuid.UUID, sealed: Sealed, event: AuditEvent) -> None:
        self.rows[user_id] = sealed
        self.events.append(event)

    async def user_settings(self, user_id: uuid.UUID) -> Sealed | None:
        return self.rows.get(user_id)

    async def put(self, keys: KeyService, user_id: uuid.UUID, settings: JSONValue) -> None:
        ref = ColumnRef("user_settings", "settings_enc", user_id, keys.active_global())
        self.rows[user_id] = await EncryptedJSON.seal(keys, ref, settings)
