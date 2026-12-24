"""Voice routes (C5, Phase 14 D2, D3, D6) with scripted services."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator
from dataclasses import replace
from functools import partial
from pathlib import Path

import httpx2
import pytest

from app.core.bodylimit import MAX_MULTIPART
from app.core.crypto.columns import JSONValue
from app.db.uuid7 import new_id
from app.services.voice.client import VoiceClient, build_voice_client
from app.services.voice.glossary import Glossary
from app.services.voice.service import PersianVoice, VoiceService
from tests.auth.conftest import error_code
from tests.chat.conftest import ListProvider, deltas
from tests.chat_api import conftest as chat_api
from tests.chat_api.conftest import Site, connect
from tests.privacy.samples import secret_samples
from tests.timing import until
from tests.voice.fakes import MP4, WAV, WEBM, MemorySettings, Pieces, VoiceHost, heard
from tests.voice.test_speech import TEST_FA

world, ready, login, site = chat_api.world, chat_api.ready, chat_api.login, chat_api.site


@pytest.fixture
def host(site: Site) -> VoiceHost:
    host = VoiceHost()
    site.app.state.voice = VoiceService(host.client())
    return host


def persian(site: Site, host: VoiceHost, voice: PersianVoice) -> None:
    site.app.state.voice = VoiceService(host.client(), voice)


def answer(response: httpx2.Response, _: httpx2.Request) -> httpx2.Response:
    return response


async def answer_id(site: Site, text: str = "An answer.", *, temporary: bool = False) -> str:
    """The id of an answer with this text."""
    site.use(ListProvider(deltas(text)))
    conversation = await site.conversation(temporary=temporary)
    reply = await site.send(conversation, {"content": "hello"})
    assert reply.status_code == 200
    tree = await site.browser.get(f"/conversations/{conversation}/tree")
    return str(tree.json()["active_leaf_id"])


# -- transcribe ----------------------------------------------------------------


@pytest.mark.parametrize("audio", [WEBM, MP4])
async def test_transcribe_returns_the_text_only(site: Site, host: VoiceHost, audio: bytes) -> None:
    reply = await site.browser.upload("/voice/transcribe", "speech", audio)
    assert (reply.status_code, reply.json()) == (200, {"text": "hello world"})
    [request] = host.requests
    assert (request.url.path, request.content) == ("/transcribe", audio)
    assert request.headers["X-Language"] == "auto"
    assert host.prompt() is None


async def test_the_language_is_auto_or_persian(site: Site, host: VoiceHost) -> None:
    good = await site.browser.upload("/voice/transcribe", "a", WEBM, {"language": "fa"})
    bad = await site.browser.upload("/voice/transcribe", "a", WEBM, {"language": "de"})
    assert (good.status_code, bad.status_code) == (200, 422)
    assert [request.headers["X-Language"] for request in host.requests] == ["fa"]


async def test_a_spoken_secret_never_reaches_the_browser(site: Site, host: VoiceHost) -> None:
    for secret in secret_samples().values():
        spoken = heard(f"my key is {secret} thanks")
        host.transcript = partial(answer, spoken)
        site.world.clock.advance(60)
        reply = await site.browser.upload("/voice/transcribe", "a", WEBM)
        assert reply.status_code == 200
        assert secret not in reply.text
        assert "[SECRET:" in reply.json()["text"]


async def test_the_glossary_is_the_prompt(site: Site, host: VoiceHost) -> None:
    keys, settings = site.app.state.key_manager.keys, MemorySettings()
    site.app.state.voice = VoiceService(host.client(), glossary=Glossary(settings, keys))
    await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert host.prompt() is None
    terms: list[JSONValue] = ["Kubernetes", "\u067e\u0627\u06cc\u062a\u0648\u0646"]
    user_id = site.world.user().id
    await settings.put(keys, user_id, {"glossary": terms, "watchlist": ["private"]})
    await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert host.prompt() == ", ".join(map(str, terms))
    await settings.put(keys, user_id, ["not", "an", "object"])
    await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert host.prompt() is None


@pytest.mark.parametrize(
    ("audio", "code"),
    [
        (b"", "EMPTY_FILE"),
        (b"ID3" + bytes(40), "AUDIO_TYPE_REJECTED"),
        (WAV, "AUDIO_TYPE_REJECTED"),
        (b"\x89PNG\r\n", "AUDIO_TYPE_REJECTED"),
    ],
)
async def test_other_files_are_refused(
    site: Site, host: VoiceHost, audio: bytes, code: str
) -> None:
    reply = await site.browser.upload("/voice/transcribe", "a.webm", audio)
    assert (reply.status_code, error_code(reply)) == (422, code)
    assert host.requests == []


async def test_a_recording_over_25_mb_is_refused(site: Site, host: VoiceHost) -> None:
    reply = await site.browser.upload("/voice/transcribe", "a", WEBM + bytes(MAX_MULTIPART))
    assert (reply.status_code, error_code(reply)) == (413, "PAYLOAD_TOO_LARGE")
    assert host.requests == []


async def test_ten_recordings_per_minute(site: Site, host: VoiceHost) -> None:
    for _ in range(10):
        assert (await site.browser.upload("/voice/transcribe", "a", WEBM)).status_code == 200
    limited = await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert (limited.status_code, error_code(limited)) == (429, "RATE_LIMITED")
    assert limited.headers["retry-after"] == "6"
    assert len(host.requests) == 10


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (413, (413, "AUDIO_TOO_LONG")),
        (415, (422, "AUDIO_TYPE_REJECTED")),
        (422, (422, "AUDIO_UNREADABLE")),
        (500, (503, "VOICE_UNAVAILABLE")),
        (302, (503, "VOICE_UNAVAILABLE")),
        (503, (503, "VOICE_BUSY")),
        (504, (503, "VOICE_TOO_SLOW")),
    ],
)
async def test_answers_of_the_recognizer(
    site: Site, host: VoiceHost, status: int, expected: tuple[int, str]
) -> None:
    host.transcript = lambda _: httpx2.Response(status, json={"error": "spoken words"})
    reply = await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert (reply.status_code, error_code(reply)) == expected
    assert "spoken words" not in reply.text
    assert reply.headers.get("retry-after") == ("5" if status == 503 else None)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx2.ConnectError, "VOICE_UNAVAILABLE"),
        (httpx2.ConnectTimeout, "VOICE_UNAVAILABLE"),
        (httpx2.ReadTimeout, "VOICE_TOO_SLOW"),
        (httpx2.RemoteProtocolError, "VOICE_UNAVAILABLE"),
    ],
)
async def test_a_recognizer_that_does_not_answer(
    site: Site, host: VoiceHost, error: type[httpx2.TransportError], code: str
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise error("synthetic", request=request)

    host.transcript = fail
    reply = await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert (reply.status_code, error_code(reply)) == (503, code)


async def test_an_invalid_transcript_is_not_repeated(site: Site, host: VoiceHost) -> None:
    host.transcript = lambda _: httpx2.Response(200, json={"words": "spoken words"})
    reply = await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert (reply.status_code, error_code(reply)) == (503, "VOICE_UNAVAILABLE")
    assert "spoken" not in reply.text


async def test_without_a_redactor_there_is_no_transcript(
    site: Site, host: VoiceHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken:
        def analyze(self, text: str, *_: object) -> None:
            raise RuntimeError(text)

    monkeypatch.setattr(site.chat.redactor, "_analyzer", Broken())
    reply = await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert (reply.status_code, error_code(reply)) == (503, "REDACTOR_UNAVAILABLE")
    assert "hello" not in reply.text


async def test_the_recording_leaves_no_file(
    site: Site, host: VoiceHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uploads over 1 MB are spooled to a file (tmpfs); it is gone before the text is asked for."""
    spool = tmp_path / "spool"
    spool.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spool))
    open_files: list[str] = []

    def look(_: httpx2.Request) -> httpx2.Response:
        for link in Path("/proc/self/fd").iterdir():
            try:
                open_files.append(str(link.readlink()))
            except OSError:
                continue
        return heard("ok")

    host.transcript = look
    reply = await site.browser.upload("/voice/transcribe", "a", WEBM + bytes(3 << 20))
    assert reply.status_code == 200
    assert open_files
    assert not [name for name in open_files if name.startswith(str(spool))]
    assert list(spool.iterdir()) == []


# -- speak ---------------------------------------------------------------------


async def test_speak_streams_the_message(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site, "**Done.** See `x`.\n```\ncode\n```")
    stream = Pieces(WAV, b"\x01\x02")
    host.speech = lambda _: httpx2.Response(200, stream=stream)
    reply = await site.browser.post("/voice/speak", {"message_id": message})
    assert (reply.status_code, reply.content) == (200, WAV + b"\x01\x02")
    assert reply.headers["content-type"] == "audio/wav"
    assert reply.headers["cache-control"] == "no-store"
    assert host.spoken() == [("Done.", "en"), ("See x.", "en")]
    assert stream.closed


async def test_a_message_of_a_temporary_chat_is_read(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site, temporary=True)
    reply = await site.browser.post("/voice/speak", {"message_id": message})
    assert reply.status_code == 200
    assert host.spoken()


async def test_messages_of_others_and_unknown_ones(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site)
    [(conversation_id, row)] = site.store.rows.items()
    site.store.rows[conversation_id] = replace(row, user_id=new_id())
    for item in (message, str(new_id())):
        reply = await site.browser.post("/voice/speak", {"message_id": item})
        assert (reply.status_code, error_code(reply)) == (404, "NOT_FOUND")
    for invalid in ({}, {"message_id": message, "text": "say this"}):
        assert (await site.browser.post("/voice/speak", invalid)).status_code == 422
    assert host.requests == []


async def test_an_answer_is_read_only_when_it_is_complete(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site)
    [answer_key] = [key for key in site.store.message_rows if str(key) == message]
    row = site.store.message_rows[answer_key]
    site.store.message_rows[answer_key] = replace(row, status="STREAMING")
    reply = await site.browser.post("/voice/speak", {"message_id": message})
    assert (reply.status_code, error_code(reply)) == (409, "MESSAGE_NOT_FINISHED")


@pytest.mark.parametrize(
    ("voice", "code"), [("device", "VOICE_ON_DEVICE"), ("off", "VOICE_LANGUAGE_OFF")]
)
async def test_persian_can_be_left_to_the_device_or_switched_off(
    site: Site, host: VoiceHost, voice: PersianVoice, code: str
) -> None:
    message = await answer_id(site, f"English first. {TEST_FA}")
    assert (await site.browser.post("/voice/speak", {"message_id": message})).status_code == 200
    assert host.spoken()[-1] == (TEST_FA, "fa")
    host.requests.clear()
    persian(site, host, voice)
    reply = await site.browser.post("/voice/speak", {"message_id": message})
    assert (reply.status_code, error_code(reply)) == (409, code)
    assert host.requests == []


async def test_a_message_without_words(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site, "```\ncode\n```")
    reply = await site.browser.post("/voice/speak", {"message_id": message})
    assert (reply.status_code, error_code(reply)) == (422, "NOTHING_TO_READ")


@pytest.mark.parametrize(
    ("status", "code"),
    [(503, "VOICE_BUSY"), (422, "VOICE_UNAVAILABLE"), (500, "VOICE_UNAVAILABLE")],
)
async def test_answers_of_the_speech_service(
    site: Site, host: VoiceHost, status: int, code: str
) -> None:
    message = await answer_id(site)
    stream = Pieces(b"details")
    host.speech = lambda _: httpx2.Response(status, stream=stream)
    reply = await site.browser.post("/voice/speak", {"message_id": message})
    assert (reply.status_code, error_code(reply)) == (503, code)
    assert stream.closed


async def test_an_absent_speech_service(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site)

    def fail(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("synthetic", request=request)

    host.speech = fail
    reply = await site.browser.post("/voice/speak", {"message_id": message})
    assert (reply.status_code, error_code(reply)) == (503, "VOICE_UNAVAILABLE")


async def test_speech_that_breaks_off_is_not_ended_properly(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site)
    stream = Pieces(WAV, error=httpx2.ReadError("synthetic"))
    host.speech = lambda _: httpx2.Response(200, stream=stream)
    wire = await connect(site, "/voice/speak", {"message_id": message})
    with pytest.raises(httpx2.ReadError):
        await wire.task
    assert wire.body == WAV
    assert wire.messages[-1]["more_body"] is True
    assert stream.closed


async def test_a_listener_who_leaves_stops_the_service(site: Site, host: VoiceHost) -> None:
    message = await answer_id(site)
    waiting = asyncio.Event()

    class Endless(Pieces):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield WAV
            waiting.set()
            await asyncio.Event().wait()

    stream = Endless()
    host.speech = lambda _: httpx2.Response(200, stream=stream)
    wire = await connect(site, "/voice/speak", {"message_id": message})
    await waiting.wait()
    wire.left.set()
    await wire.task
    await until(lambda: stream.closed)


# -- guards --------------------------------------------------------------------


async def test_both_routes_need_a_session_and_the_csrf_token(site: Site, host: VoiceHost) -> None:
    stranger = site.world.browser()
    assert (await stranger.upload("/voice/transcribe", "a", WEBM)).status_code == 401
    assert (await stranger.post("/voice/speak", {})).status_code == 401
    headers: dict[str, str | None] = {"X-CSRF-Token": None}
    for path in ("/voice/transcribe", "/voice/speak"):
        reply = await site.browser.send("POST", path, {}, headers=headers)
        assert (reply.status_code, error_code(reply)) == (403, "CSRF_REJECTED")
    assert host.requests == []


async def test_without_the_profile_voice_is_unavailable(site: Site) -> None:
    site.app.state.voice = VoiceService(VoiceClient(None, None))
    message = await answer_id(site)
    for reply in (
        await site.browser.upload("/voice/transcribe", "a", WEBM),
        await site.browser.post("/voice/speak", {"message_id": message}),
    ):
        assert (reply.status_code, error_code(reply)) == (503, "VOICE_UNAVAILABLE")
    site.app.state.voice = None
    reply = await site.browser.upload("/voice/transcribe", "a", WEBM)
    assert (reply.status_code, error_code(reply)) == (503, "SERVICE_UNAVAILABLE")


async def test_the_client_ignores_the_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://egress-gateway:3128")
    client = build_voice_client("http://stt:9000")
    assert client is not None
    assert not client.trust_env
    assert not client.follow_redirects
    await VoiceClient(client, None).aclose()
    assert client.is_closed
    assert build_voice_client(None) is None
