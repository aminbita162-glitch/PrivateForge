"""HTTP layer of the voice services on loopback, with scripted engines (Phase 14 D1, D2)."""

from __future__ import annotations

import base64
import http.client
import json
import os
import struct
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

import stt_server
import tts_server
from fake_stt import WORDS, FakeEngine
from fake_tts import RATE, ToneEngine
from stt_engine import usable_cpus
from stt_server import Job, Transcript, sniff
from tts_engine import PiperEngine
from voice_http import RefusalError, VoiceServer

WEBM = b"\x1a\x45\xdf\xa3" + bytes(60)
Reply = tuple[int, dict[str, str], bytes]


@contextmanager
def serving(server: VoiceServer) -> Iterator[int]:
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def call(port: int, path: str, body: bytes | None, headers: dict[str, str] | None = None) -> Reply:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        connection.request("GET" if body is None else "POST", path, body, headers or {})
        reply = connection.getresponse()
        return (
            reply.status,
            {name.lower(): value for name, value in reply.getheaders()},
            reply.read(),
        )
    finally:
        connection.close()


def error(reply: Reply) -> tuple[int, str]:
    return reply[0], json.loads(reply[2])["error"]


@pytest.fixture
def stt() -> Iterator[int]:
    with serving(stt_server.create_server(FakeEngine(), ("127.0.0.1", 0))) as port:
        yield port


@pytest.fixture
def tts() -> Iterator[int]:
    with serving(tts_server.create_server(ToneEngine(), ("127.0.0.1", 0))) as port:
        yield port


def speech(*segments: tuple[str, str]) -> bytes:
    items = [{"text": text, "language": language} for text, language in segments]
    return json.dumps({"segments": items}).encode()


def test_health(stt: int, tts: int) -> None:
    for port in (stt, tts):
        assert call(port, "/health", None)[0] == 200
        assert error(call(port, "/other", None)) == (404, "NOT_FOUND")
        assert error(call(port, "/other", b"x")) == (404, "NOT_FOUND")


def test_transcribe(stt: int) -> None:
    prompt = base64.b64encode("Kubernetes, \u067e\u0627\u06cc\u062a\u0648\u0646".encode()).decode()
    status, headers, body = call(stt, "/transcribe", WEBM, {"X-Language": "fa", "X-Prompt": prompt})
    result = json.loads(body)
    assert (status, headers["cache-control"]) == (200, "no-store")
    assert result["text"].startswith(WORDS)
    assert result["text"].endswith("Prompt: Kubernetes, \u067e\u0627\u06cc\u062a\u0648\u0646")
    assert result["language"] == "fa"


def test_transcribe_refusals(stt: int) -> None:
    assert error(call(stt, "/transcribe", b"ID3" + bytes(60))) == (415, "AUDIO_TYPE_REJECTED")
    assert error(call(stt, "/transcribe", WEBM, {"X-Language": "de"})) == (400, "LANGUAGE_INVALID")
    assert error(call(stt, "/transcribe", WEBM, {"X-Prompt": "%%"})) == (400, "PROMPT_INVALID")
    too_long = {"Content-Length": str(stt_server.MAX_AUDIO_BYTES + 1)}
    assert error(call(stt, "/transcribe", b"", too_long)) == (413, "TOO_LARGE")
    assert error(call(stt, "/transcribe", b"", {"Content-Length": "-1"})) == (
        411,
        "LENGTH_REQUIRED",
    )


def test_one_recording_at_a_time() -> None:
    entered, leave = threading.Event(), threading.Event()

    class SlowEngine:
        def transcribe(self, job: Job) -> Transcript:
            entered.set()
            assert leave.wait(20)
            return Transcript("done", "en", 1.0)

    replies: list[Reply] = []
    with serving(stt_server.create_server(SlowEngine(), ("127.0.0.1", 0))) as port:
        first = threading.Thread(
            target=lambda: replies.append(call(port, "/transcribe", WEBM)),
        )
        first.start()
        assert entered.wait(20)
        second = call(port, "/transcribe", WEBM)
        leave.set()
        first.join()
        third = call(port, "/transcribe", WEBM)
    assert error(second) == (503, "BUSY")
    assert second[1]["retry-after"] == "5"
    assert [replies[0][0], third[0]] == [200, 200]


def test_an_engine_error_closes_the_connection_and_names_only_its_type(
    capsys: pytest.CaptureFixture[str],
) -> None:
    class BrokenEngine:
        def transcribe(self, job: Job) -> Transcript:
            message = "holds spoken words"
            raise RuntimeError(message)

    with serving(stt_server.create_server(BrokenEngine(), ("127.0.0.1", 0))) as port:
        for _ in range(2):
            with pytest.raises(http.client.RemoteDisconnected):
                call(port, "/transcribe", WEBM)
    assert capsys.readouterr().err == "voice: request failed: RuntimeError\n" * 2


@pytest.mark.parametrize(
    ("audio", "container"),
    [
        (WEBM, "matroska"),
        (b"\x00\x00\x00\x20ftypiso5" + bytes(20), "mp4"),
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "wav"),
    ],
)
def test_sniff(audio: bytes, container: str) -> None:
    assert sniff(audio) == container


@pytest.mark.parametrize("audio", [b"", b"OggS" + bytes(30), b"\x1a\x45\xdf", b"RIFFxxxxAVI "])
def test_sniff_refuses_everything_else(audio: bytes) -> None:
    with pytest.raises(RefusalError):
        sniff(audio)


@pytest.mark.parametrize(
    ("limit", "cpus"), [("200000 100000\n", 2), ("50000 100000\n", 1), ("max 100000\n", None)]
)
def test_the_recognizer_uses_the_cpus_of_its_container(
    tmp_path: Path, limit: str, cpus: int | None
) -> None:
    """With one thread per core of the host it was four times slower (ADR-031)."""
    file = tmp_path / "cpu.max"
    file.write_text(limit, encoding="ascii")
    cores = len(os.sched_getaffinity(0))
    assert usable_cpus(file) == min(cores, cpus or cores)
    assert usable_cpus(tmp_path / "missing") == cores


def test_synthesize_streams_one_wav(tts: int) -> None:
    status, headers, body = call(tts, "/synthesize", speech(("one two", "en"), ("three", "fa")))
    assert (status, headers["content-type"]) == (200, "audio/wav")
    assert headers["transfer-encoding"] == "chunked"
    assert (body[:4], body[8:16], body[36:40]) == (b"RIFF", b"WAVEfmt ", b"data")
    assert struct.unpack("<HHI", body[20:28]) == (1, 1, RATE)
    seconds = (len(body) - 44) / 2 / RATE
    assert seconds == pytest.approx(3 * 0.1 + 2 * tts_server.PAUSE_S, abs=0.01)


@pytest.mark.parametrize("repeatable", [True, False])
def test_the_benchmark_can_switch_the_random_variation_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repeatable: bool
) -> None:
    """With random speech one build had a word error rate between 0.53 and 0.74 (ADR-031)."""
    used: list[object] = []

    class Voice:
        config = SimpleNamespace(sample_rate=RATE)

        def synthesize(self, _text: str, variation: object) -> list[SimpleNamespace]:
            used.append(variation)
            return [SimpleNamespace(audio_int16_bytes=b"\x00\x00")]

    piper = ModuleType("piper_tts")
    monkeypatch.setattr(piper, "SynthesisConfig", dict, raising=False)
    loader = SimpleNamespace(load=lambda _path, download_dir: Voice())
    monkeypatch.setattr(piper, "PiperVoice", loader, raising=False)
    monkeypatch.setitem(sys.modules, "piper_tts", piper)
    (tmp_path / "voice.onnx").touch()
    engine = PiperEngine(tmp_path, {"en": "voice"}, repeatable=repeatable)
    assert b"".join(engine.speak("one", "en")) == b"\x00\x00"
    assert used == [{"noise_scale": 0.0, "noise_w_scale": 0.0} if repeatable else None]


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"[]",
        b"{}",
        b'{"segments": []}',
        b'{"segments": ["x"]}',
        b'{"segments": [{"text": " ", "language": "en"}]}',
        b'{"segments": [{"text": "x", "language": "en", "file": "/etc/passwd"}]}',
        b'{"segments": [{"text": "x", "language": "en"}], "more": 1}',
    ],
)
def test_synthesize_refuses_an_invalid_body(tts: int, body: bytes) -> None:
    assert error(call(tts, "/synthesize", body)) == (400, "BODY_INVALID")


def test_synthesize_refuses_an_unknown_language(tts: int) -> None:
    reply = call(tts, "/synthesize", speech(("hallo", "de")))
    assert error(reply) == (422, "LANGUAGE_UNAVAILABLE")


def test_an_error_in_the_middle_leaves_the_stream_open_ended() -> None:
    class HalfEngine(ToneEngine):
        def speak(self, text: str, language: str) -> Iterator[bytes]:
            if text == "bad":
                raise RuntimeError
            yield from super().speak(text, language)

    with serving(tts_server.create_server(HalfEngine(), ("127.0.0.1", 0))) as port:
        with pytest.raises(http.client.IncompleteRead):
            call(port, "/synthesize", speech(("good", "en"), ("bad", "en")))
        # The slot of the broken stream is free again.
        for _ in range(tts_server.MAX_STREAMS + 1):
            assert call(port, "/synthesize", speech(("good", "en")))[0] == 200


def test_the_number_of_streams_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tts_server, "MAX_STREAMS", 1)
    entered, leave = threading.Event(), threading.Event()

    class SlowEngine(ToneEngine):
        def speak(self, text: str, language: str) -> Iterator[bytes]:
            entered.set()
            assert leave.wait(20)
            yield from super().speak(text, language)

    replies: list[Reply] = []
    with serving(tts_server.create_server(SlowEngine(), ("127.0.0.1", 0))) as port:
        first = threading.Thread(
            target=lambda: replies.append(call(port, "/synthesize", speech(("x", "en")))),
        )
        first.start()
        assert entered.wait(20)
        second = call(port, "/synthesize", speech(("x", "en")))
        leave.set()
        first.join()
        third = call(port, "/synthesize", speech(("x", "en")))
    assert error(second) == (503, "BUSY")
    assert [replies[0][0], third[0]] == [200, 200]
