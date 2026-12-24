"""Dictation and read-aloud (Phase 14 D2, ADR-015): local services only, nothing is stored."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final, Literal

from app.core.errors import ApiError
from app.services.privacy.redaction import Redactor
from app.services.voice.client import Speech, VoiceClient
from app.services.voice.glossary import Glossary
from app.services.voice.speech import segments

#: Persian text is read by the local service, by a local voice of the device, or not at all (OD-5).
PersianVoice = Literal["server", "device", "off"]

_WEBM: Final = b"\x1a\x45\xdf\xa3"
_MP4: Final = b"ftyp"


def check_recording(audio: bytes) -> None:
    """WebM or MP4 by content: the two containers that browsers record (ADR-031)."""
    if not audio:
        raise ApiError(422, "EMPTY_FILE")
    if not audio.startswith(_WEBM) and audio[4:8] != _MP4:
        raise ApiError(422, "AUDIO_TYPE_REJECTED")


@dataclass(frozen=True)
class VoiceService:
    client: VoiceClient
    persian: PersianVoice = "server"
    glossary: Glossary | None = None

    async def transcribe(
        self,
        user_id: uuid.UUID,
        audio: bytes,
        language: Literal["auto", "fa"],
        redactor: Redactor,
    ) -> str:
        """The words of a recording; a spoken secret is masked before anybody sees it."""
        check_recording(audio)
        prompt = None if self.glossary is None else await self.glossary.prompt(user_id)
        text = await self.client.transcribe(audio, language, prompt)
        return (await redactor.mask_secrets(text)).text

    async def speak(self, text: str) -> Speech:
        found = segments(text)
        if not found:
            raise ApiError(422, "NOTHING_TO_READ")
        if self.persian != "server" and any(item.language == "fa" for item in found):
            code = "VOICE_ON_DEVICE" if self.persian == "device" else "VOICE_LANGUAGE_OFF"
            raise ApiError(409, code)
        return await self.client.speak(found)
