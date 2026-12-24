"""Self-check inside of the voice images, without a model and without a network (Phase 14 D1).

Run by `scripts/net.sh voice`: python voice_image_check.py stt|tts
  stt  decodes what MediaRecorder produces: WebM with Opus (Chrome, Firefox) and MP4 with AAC
       (Safari), plus WAV for the benchmark; refuses broken and too long recordings
  tts  the phonemizer knows both languages
"""

from __future__ import annotations

import importlib
import io
import sys
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

from voice_http import RefusalError

RATE = 48_000


def record(container: str, codec: str, seconds: int) -> bytes:
    """A recording of a quiet tone."""
    av: Any = importlib.import_module("av")
    np: Any = importlib.import_module("numpy")
    output = io.BytesIO()
    options = {"movflags": "frag_keyframe+empty_moov"} if container == "mp4" else {}
    with av.open(output, mode="w", format=container, options=options) as media:
        stream = media.add_stream(codec, rate=RATE, layout="mono")
        time = np.arange(RATE) / RATE
        second = (np.sin(2 * np.pi * 440 * time) * 8000).astype("int16").reshape(1, -1)
        for index in range(seconds):
            frame = av.AudioFrame.from_ndarray(second, format="s16", layout="mono")
            frame.sample_rate = RATE
            frame.pts = index * RATE
            for packet in stream.encode(frame):
                media.mux(packet)
        for packet in stream.encode(None):
            media.mux(packet)
    return output.getvalue()


def refusal(audio: bytes, container: str) -> tuple[HTTPStatus, str]:
    engine: Any = importlib.import_module("stt_engine")
    try:
        engine.decode(audio, container)
    except RefusalError as error:
        return error.status, error.code
    return HTTPStatus.OK, ""


def check(name: str, passed: bool) -> bool:
    sys.stdout.write(f"{'PASS' if passed else 'FAIL'} {name}\n")
    return passed


def missing_model(start: Callable[..., object], *arguments: object) -> bool:
    """The service ends with a hint in place of a download."""
    try:
        start(*arguments)
    except SystemExit as end:
        return "fetch_models.sh --voice" in str(end.code)
    return False


def check_stt() -> list[bool]:
    engine: Any = importlib.import_module("stt_engine")
    server: Any = importlib.import_module("stt_server")
    importlib.import_module("faster_whisper")
    results = []
    for container, codec in (("webm", "libopus"), ("mp4", "aac"), ("wav", "pcm_s16le")):
        audio = record(container, codec, 3)
        seconds = len(engine.decode(audio, server.sniff(audio))) / engine.SAMPLE_BYTES / engine.RATE
        results.append(
            check(f"stt decodes {container} with {codec}: {seconds:.2f} s", 2.9 < seconds < 3.2)
        )
    long = record("webm", "libopus", server.MAX_SECONDS + server.GRACE_SECONDS + 2)
    results.append(
        check(
            f"stt refuses more than ten minutes ({len(long)} bytes)",
            refusal(long, "matroska") == (HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "AUDIO_TOO_LONG"),
        )
    )
    unreadable = (HTTPStatus.UNPROCESSABLE_ENTITY, "AUDIO_UNREADABLE")
    broken = b"\x1a\x45\xdf\xa3" + bytes(200)
    results.append(
        check("stt refuses a broken recording", refusal(broken, "matroska") == unreadable)
    )
    results.append(
        check("stt needs a fetched model", missing_model(engine.WhisperEngine, Path("/models/x")))
    )
    return results


def check_tts() -> list[bool]:
    engine: Any = importlib.import_module("tts_engine")
    phonemizer: Any = importlib.import_module("piper_tts.phonemize_espeak").EspeakPhonemizer()
    results = [
        check(f"tts has phonemes for {voice}", bool(phonemizer.phonemize(voice, text)))
        for voice, text in (("en-us", "hello"), ("fa", "\u0633\u0644\u0627\u0645"))
    ]
    results.append(
        check(
            "tts needs fetched voices",
            missing_model(engine.PiperEngine, Path("/models"), {"en": "x"}),
        )
    )
    return results


if __name__ == "__main__":
    outcome = {"stt": check_stt, "tts": check_tts}[sys.argv[1]]()
    raise SystemExit(0 if all(outcome) else 1)
