"""Text to speech service: POST /synthesize with {"segments": [{"text", "language"}]} (D1, D2).

The answer is one WAV stream (16 bit, mono) that is sent while it is made; its length is not
known at the start, so the sizes in the header hold the highest value. Nothing is stored.
"""

from __future__ import annotations

import importlib
import json
import os
import struct
import threading
from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path
from typing import Final, Protocol

from voice_http import RefusalError, VoiceHandler, VoiceServer

PORT: Final = 9001
MAX_BODY_BYTES: Final = 2 * 1024 * 1024
MAX_STREAMS: Final = 2
PAUSE_S: Final = 0.2
_UNKNOWN: Final = 0xFFFFFFFF
_FIELDS: Final = {"text", "language"}

Segment = tuple[str, str]


class Engine(Protocol):
    @property
    def sample_rate(self) -> int: ...

    @property
    def languages(self) -> frozenset[str]: ...

    def speak(self, text: str, language: str) -> Iterator[bytes]:
        """Samples of one segment: 16 bit little endian, mono."""


def wav_header(sample_rate: int) -> bytes:
    """RIFF header of a stream without a known end."""
    return b"".join(
        (
            b"RIFF",
            struct.pack("<I", _UNKNOWN),
            b"WAVEfmt ",
            struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16),
            b"data",
            struct.pack("<I", _UNKNOWN),
        )
    )


def parse_segments(body: bytes, languages: frozenset[str]) -> list[Segment]:
    try:
        value = json.loads(body)
    except ValueError:
        value = None
    items = value.get("segments") if isinstance(value, dict) and len(value) == 1 else None
    if not isinstance(items, list) or not items:
        raise RefusalError(HTTPStatus.BAD_REQUEST, "BODY_INVALID")
    segments: list[Segment] = []
    for item in items:
        if not isinstance(item, dict) or set(item) != _FIELDS:
            raise RefusalError(HTTPStatus.BAD_REQUEST, "BODY_INVALID")
        text, language = item["text"], item["language"]
        if not isinstance(text, str) or not text.strip() or not isinstance(language, str):
            raise RefusalError(HTTPStatus.BAD_REQUEST, "BODY_INVALID")
        if language not in languages:
            raise RefusalError(HTTPStatus.UNPROCESSABLE_ENTITY, "LANGUAGE_UNAVAILABLE")
        segments.append((text, language))
    return segments


def create_server(engine: Engine, address: tuple[str, int]) -> VoiceServer:
    slots = threading.BoundedSemaphore(MAX_STREAMS)
    #: Streams take turns segment by segment, so a slow listener blocks nobody.
    synthesis = threading.Lock()

    def pieces(segments: list[Segment]) -> Iterator[bytes]:
        pause = bytes(2 * int(engine.sample_rate * PAUSE_S))
        for text, language in segments:
            with synthesis:
                samples = b"".join(engine.speak(text, language))
            if samples:
                yield samples + pause

    class Handler(VoiceHandler):
        route = "/synthesize"
        max_body = MAX_BODY_BYTES

        def answer(self, body: bytes) -> None:
            segments = parse_segments(body, engine.languages)
            if not slots.acquire(blocking=False):
                raise RefusalError(HTTPStatus.SERVICE_UNAVAILABLE, "BUSY")
            try:
                self._stream(pieces(segments))
            finally:
                slots.release()

        def _stream(self, audio: Iterator[bytes]) -> None:
            # Made before the status line, so that an engine that fails at once sends no audio.
            first = next(audio, b"")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self._chunk(wav_header(engine.sample_rate) + first)
            for samples in audio:
                self._chunk(samples)
            # Without this closing chunk the reader knows that the audio is not complete.
            self.wfile.write(b"0\r\n\r\n")

        def _chunk(self, data: bytes) -> None:
            self.wfile.write(f"{len(data):x}\r\n".encode("ascii") + data + b"\r\n")

    return VoiceServer(address, Handler)


def main() -> None:
    voices = {"en": os.environ["PF_TTS_VOICE_EN"], "fa": os.environ["PF_TTS_VOICE_FA"]}
    engine: Engine = importlib.import_module("tts_engine").PiperEngine(
        Path("/models"), voices, repeatable=os.environ.get("PF_TTS_REPEATABLE") == "1"
    )
    create_server(engine, (os.environ["PF_VOICE_HOST"], PORT)).serve_forever()


if __name__ == "__main__":
    main()
