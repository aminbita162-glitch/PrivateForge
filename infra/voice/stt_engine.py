"""faster-whisper behind the Engine protocol of stt_server (Phase 14 D1)."""

from __future__ import annotations

import importlib
import io
import logging
import os
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final

from stt_server import GRACE_SECONDS, MAX_SECONDS, Job, Transcript
from voice_http import RefusalError

RATE: Final = 16_000
SAMPLE_BYTES: Final = 2
#: Demuxers of FFmpeg that a recording may reach; the content decides, nothing is guessed.
FORMATS: Final = {"matroska": "matroska", "mp4": "mp4", "wav": "wav"}


def decode(audio: bytes, container: str) -> bytes:
    """Mono samples at 16 kHz, 16 bit little endian.

    Stops at the time limit, however small the file is.
    """
    av: Any = importlib.import_module("av")
    limit = (MAX_SECONDS + GRACE_SECONDS) * RATE * SAMPLE_BYTES
    found = bytearray()
    try:
        with av.open(io.BytesIO(audio), mode="r", format=FORMATS[container]) as media:
            if not media.streams.audio:
                raise RefusalError(HTTPStatus.UNPROCESSABLE_ENTITY, "AUDIO_UNREADABLE")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            frames = media.decode(media.streams.audio[0])
            finished = False
            while not finished:
                frame = next(frames, None)
                # The last call without a frame returns what the resampler still holds.
                finished = frame is None
                for piece in resampler.resample(frame):
                    found += piece.to_ndarray().tobytes()
                    if len(found) > limit:
                        raise RefusalError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "AUDIO_TOO_LONG")
    except (av.error.FFmpegError, ValueError):
        raise RefusalError(HTTPStatus.UNPROCESSABLE_ENTITY, "AUDIO_UNREADABLE") from None
    if not found:
        raise RefusalError(HTTPStatus.UNPROCESSABLE_ENTITY, "AUDIO_UNREADABLE")
    return bytes(found)


def usable_cpus(limit: Path = Path("/sys/fs/cgroup/cpu.max")) -> int:
    """The CPU limit of the container. More threads than that only wait for each other."""
    cores = len(os.sched_getaffinity(0))
    try:
        quota, period = limit.read_text(encoding="ascii").split()
        return max(1, min(cores, int(quota) // int(period)))
    except (OSError, ValueError):
        # No limit ("max") or no control group.
        return cores


class WhisperEngine:
    """Loads the model from its directory; the hub client is offline (Dockerfile)."""

    def __init__(self, directory: Path) -> None:
        if not (directory / "model.bin").is_file():
            msg = "stt: the model is missing; run scripts/fetch_models.sh --voice"
            raise SystemExit(msg)
        whisper: Any = importlib.import_module("faster_whisper")
        self._numpy: Any = importlib.import_module("numpy")
        self._vad: Any = importlib.import_module("faster_whisper.vad")
        # Its messages can hold parts of a transcript.
        logging.getLogger("faster_whisper").setLevel(logging.ERROR)
        self._model: Any = whisper.WhisperModel(
            str(directory),
            device="cpu",
            compute_type="int8",
            cpu_threads=usable_cpus(),
            local_files_only=True,
        )

    def transcribe(self, job: Job) -> Transcript:
        raw = decode(job.audio, job.container)
        samples = self._numpy.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
        duration = len(samples) / RATE
        # The model invents text for silence, so silence never reaches it.
        if not self._vad.get_speech_timestamps(samples):
            return Transcript("", job.language or "", duration)
        segments, info = self._model.transcribe(
            samples,
            language=job.language,
            task="transcribe",
            initial_prompt=job.prompt,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        texts: list[str] = []
        for segment in segments:
            texts.append(str(segment.text).strip())
            if time.monotonic() > job.deadline:
                raise RefusalError(HTTPStatus.GATEWAY_TIMEOUT, "TOO_SLOW")
        return Transcript(" ".join(filter(None, texts)), str(info.language), duration)
