"""Dictation and read-aloud on a real PostgreSQL, with the HTTP layer of the voice services.

Run by `scripts/net.sh db`. The engines are scripted (tests/net/stub_voice); everything between
the browser and the engine is real (Phase 14 D2, D3, G37).
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import httpx
import pytest_asyncio
from sqlalchemy import func, insert, select

import stt_server
import tts_server
from app.core.crypto.columns import ColumnRef, EncryptedJSON
from app.db.models import metadata
from app.db.uuid7 import new_id
from app.services.voice.client import VoiceClient, build_voice_client
from app.services.voice.service import VoiceService
from chat_env import Env, running_env, serving
from fake_stt import WORDS, FakeEngine, spoken_secret
from fake_tts import ToneEngine
from voice_http import VoiceServer

WEBM = b"\x1a\x45\xdf\xa3" + bytes(2 << 20)


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    async with running_env(tmp_path) as env:
        yield env


@contextmanager
def running(server: VoiceServer) -> Iterator[str]:
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


async def rows(env: Env) -> dict[str, int]:
    counts: dict[str, int] = {}
    async with env.owner.connect() as conn:
        for name, table in metadata.tables.items():
            query = select(func.count()).select_from(table)
            counts[name] = int((await conn.execute(query)).scalar_one())
    return counts


async def save_glossary(env: Env, user_id: uuid.UUID, terms: list[str]) -> None:
    keys = env.app.state.key_manager.keys
    ref = ColumnRef("user_settings", "settings_enc", user_id, keys.active_global())
    sealed = await EncryptedJSON.seal(keys, ref, {"glossary": [*terms]})
    async with env.owner.begin() as conn:
        table = metadata.tables["user_settings"]
        await conn.execute(insert(table).values(user_id=user_id, settings_enc=sealed))


async def test_voice_from_the_browser_to_the_engine_and_nothing_in_the_database(env: Env) -> None:
    user = await env.user()
    await save_glossary(env, user.id, ["Kubernetes", "pgvector"])
    address = ("127.0.0.1", 0)
    with (
        running(stt_server.create_server(FakeEngine(), address)) as stt,
        running(tts_server.create_server(ToneEngine(), address)) as tts,
    ):
        voice = env.app.state.voice
        assert isinstance(voice, VoiceService)
        client = VoiceClient(build_voice_client(stt), build_voice_client(tts))
        env.app.state.voice = replace(voice, client=client)
        async with serving(env.app) as port, httpx.AsyncClient(timeout=30) as http:
            base = f"http://127.0.0.1:{port}/api/v1"
            headers = await env.headers(user, port)
            made = await http.post(f"{base}/conversations", json={}, headers=headers)
            question = {"content": "Read this. And this."}
            await http.post(
                f"{base}/conversations/{made.json()['id']}/messages",
                json=question,
                headers={**headers, "Idempotency-Key": f"key-{new_id()}"},
            )
            tree = await http.get(f"{base}/conversations/{made.json()['id']}/tree", headers=headers)
            before = await rows(env)

            heard = await http.post(
                f"{base}/voice/transcribe", files={"upload": ("speech", WEBM)}, headers=headers
            )
            assert heard.status_code == 200
            text = heard.json()["text"]
            assert text.startswith(f"{WORDS} [SECRET:")
            assert text.endswith("Prompt: Kubernetes, pgvector")
            assert spoken_secret() not in text

            [asked] = [item for item in tree.json()["messages"] if item["role"] == "user"]
            speech = await http.post(
                f"{base}/voice/speak", json={"message_id": asked["id"]}, headers=headers
            )
            assert (speech.status_code, speech.content[:4]) == (200, b"RIFF")
            assert len(speech.content) > 44 + 4 * 2 * 2205
            assert await rows(env) == before
        await client.aclose()
