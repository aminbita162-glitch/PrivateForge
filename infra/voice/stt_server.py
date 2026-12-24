"""Speech to text service: POST /transcribe with the recording as the body (Phase 14 D1, D2).

Headers: X-Language (auto or fa), X-Prompt (Base64 of UTF-8 text, optional). The recording and
its samples exist in the memory of this process only and are gone with the request.
"""

from __future__ import annotations

import base64
import binascii
import importlib
import os
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Final, Protocol

from voice_http import RefusalError, VoiceHandler, VoiceServer

PORT: Final = 9000
MAX_AUDIO_BYTES: Final = 25 * 1024 * 1024
MAX_SECONDS: Final = 600
#: A recorder that stops at the limit still delivers a little more.
GRACE_SECONDS: Final = 5
#: Ten minutes of audio at the highest accepted real time factor (0.5).
DEADLINE_S: Final = 300.0
MAX_PROMPT_CHARS: Final = 2000
LANGUAGES: Final = {"auto": None, "fa": "fa"}


@dataclass(frozen=True)
class Job:
    """One recording; `container` is a name of sniff()."""

    audio: bytes
    container: str
    language: str | None
    prompt: str | None
    #: time.monotonic() at which the engine has to give up.
    deadline: float


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str
    duration_s: float


class Engine(Protocol):
    def transcribe(self, job: Job) -> Transcript: ...


def sniff(audio: bytes) -> str:
    """The container by its first bytes; whatever the client calls it does not count."""
    if audio.startswith(b"\x1a\x45\xdf\xa3"):
        return "matroska"
    if audio[4:8] == b"ftyp":
        return "mp4"
    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        return "wav"
    raise RefusalError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "AUDIO_TYPE_REJECTED")


def decode_prompt(value: str | None) -> str | None:
    if not value:
        return None
    try:
        text = base64.b64decode(value, validate=True).decode("utf-8")
    except (binascii.Error, ValueError):
        raise RefusalError(HTTPStatus.BAD_REQUEST, "PROMPT_INVALID") from None
    return text[:MAX_PROMPT_CHARS] or None


def create_server(engine: Engine, address: tuple[str, int]) -> VoiceServer:
    """One recording at a time: the engine uses every core for it."""
    running = threading.Lock()

    class Handler(VoiceHandler):
        route = "/transcribe"
        max_body = MAX_AUDIO_BYTES

        def answer(self, body: bytes) -> None:
            language = self.headers.get("X-Language", "auto")
            if language not in LANGUAGES:
                raise RefusalError(HTTPStatus.BAD_REQUEST, "LANGUAGE_INVALID")
            job = Job(
                audio=body,
                container=sniff(body),
                language=LANGUAGES[language],
                prompt=decode_prompt(self.headers.get("X-Prompt")),
                deadline=time.monotonic() + DEADLINE_S,
            )
            if not running.acquire(blocking=False):
                raise RefusalError(HTTPStatus.SERVICE_UNAVAILABLE, "BUSY")
            try:
                result = engine.transcribe(job)
            finally:
                running.release()
            self.send_json(
                HTTPStatus.OK,
                {
                    "text": result.text,
                    "language": result.language,
                    "duration_s": round(result.duration_s, 3),
                },
            )

    return VoiceServer(address, Handler)


def main() -> None:
    directory = Path("/models") / os.environ["PF_STT_MODEL"]
    engine: Engine = importlib.import_module("stt_engine").WhisperEngine(directory)
    create_server(engine, (os.environ["PF_VOICE_HOST"], PORT)).serve_forever()


if __name__ == "__main__":
    main()
