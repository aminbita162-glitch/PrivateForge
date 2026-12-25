"""Piper behind the Engine protocol of tts_server (Phase 14 D1, ADR-031).

Piper is GPL-3.0. It is imported in this container only; the application talks to it over HTTP.
"""

from __future__ import annotations

import importlib
import logging
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any


class PiperEngine:
    """One voice per language, all with the same sample rate.

    Piper varies tone and timing at random. `repeatable` switches that off, so that the same
    text always gives the same samples; the benchmark needs it (scripts/voice_eval.sh).
    """

    def __init__(
        self, directory: Path, voices: Mapping[str, str], *, repeatable: bool = False
    ) -> None:
        paths = {language: directory / f"{name}.onnx" for language, name in voices.items()}
        if not all(path.is_file() for path in paths.values()):
            msg = "tts: a voice is missing; run scripts/fetch_models.sh --voice"
            raise SystemExit(msg)
        piper: Any = importlib.import_module("piper_tts")
        # Its messages can hold parts of a text.
        logging.getLogger("piper_tts").setLevel(logging.ERROR)
        self._voices: dict[str, Any] = {
            language: piper.PiperVoice.load(path, download_dir="/nonexistent")
            for language, path in paths.items()
        }
        rates = {int(voice.config.sample_rate) for voice in self._voices.values()}
        if len(rates) != 1:
            msg = "tts: the voices have different sample rates"
            raise SystemExit(msg)
        self._rate = rates.pop()
        # None: the values of the voice.
        self._variation: Any = (
            piper.SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0) if repeatable else None
        )

    @property
    def sample_rate(self) -> int:
        return self._rate

    @property
    def languages(self) -> frozenset[str]:
        return frozenset(self._voices)

    def speak(self, text: str, language: str) -> Iterator[bytes]:
        # Double brackets switch Piper to raw phonemes; a message is always plain text.
        plain = re.sub(r"\[{2,}", "[", text)
        for chunk in self._voices[language].synthesize(plain, self._variation):
            yield bytes(chunk.audio_int16_bytes)
