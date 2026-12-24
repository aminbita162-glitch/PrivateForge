"""The text to speech service with a tone in place of a voice: the real HTTP layer, no model."""

from __future__ import annotations

import math
import os
import struct
from collections.abc import Iterator

from tts_server import PORT, create_server

RATE = 22_050
SECONDS_PER_WORD = 0.1


class ToneEngine:
    sample_rate = RATE
    languages = frozenset({"en", "fa"})

    def speak(self, text: str, language: str) -> Iterator[bytes]:
        pitch = 440 if language == "en" else 330
        for _ in text.split():
            count = int(RATE * SECONDS_PER_WORD)
            wave = (int(8000 * math.sin(2 * math.pi * pitch * n / RATE)) for n in range(count))
            yield struct.pack(f"<{count}h", *wave)


def main() -> None:
    create_server(ToneEngine(), (os.environ["PF_VOICE_HOST"], PORT)).serve_forever()


if __name__ == "__main__":
    main()
