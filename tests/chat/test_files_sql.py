"""Purge (G33), quarantine (G40) and a killed worker (CH-6) on a real PostgreSQL.

Run by `scripts/net.sh db` with PF_CHAT_TEST_DB (see chat_env.py). The parser process is
replaced by a stand-in here; the real one runs in scripts/ocr_eval.sh and in the e2e suite.
"""

from __future__ import annotations

import asyncio
import io
import os
import signal
import sys
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import func, select
from worker_child import MARKER, processor

from app.cli.main import build_parser, cmd_purge
from app.core.clock import FrozenClock, SystemClock
from app.core.crypto.aead import CryptoError
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.db.auditlog import SqlAuditLog
from app.db.filestore import SqlFileStore, SqlJobQueue
from app.db.models import metadata
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.files.service import FileParts, FileService
from app.services.files.store import JOB_PROCESS, JOB_PURGE, JOB_RECONCILE
from app.services.files.vault import Vault, VaultError
from app.workers.purge import build_handlers
from app.workers.queue import POLL_S, STALE_AFTER_S, WorkerLoop
from chat_env import Env, running_env

TABLES = {
    "conversations": "id",
    "messages": "conversation_id",
    "pseudonym_map": "conversation_id",
    "conversation_keys": "conversation_id",
    "files": "conversation_id",
}


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        yield running


def png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (400, 100), (255, 255, 255)).save(buffer, format="PNG")
    return buffer.getvalue()


@dataclass
class Files:
    env: Env
    vault: Vault
    service: FileService
    #: One item: what the type detector answers.
    detected: list[str]

    @property
    def keys(self) -> KeyService:
        keys = self.env.app.state.key_manager.keys
        assert isinstance(keys, KeyService)
        return keys

    @property
    def store(self) -> SqlFileStore:
        return SqlFileStore(self.env.engine)

    async def upload(
        self, user: uuid.UUID, where: uuid.UUID, content: bytes, mime: str
    ) -> uuid.UUID:
        self.detected[0] = mime
        view = await self.service.upload(
            user_id=user, conversation_id=where, original_name="name.bin", content=content
        )
        return view.id

    async def work(self, clock: FrozenClock | SystemClock | None = None) -> None:
        """Run the worker loop until no job of the pipeline is due."""
        stop = asyncio.Event()

        async def idle(seconds: float) -> None:
            """The poll interval means an empty queue; the heartbeat of a job just waits."""
            if seconds == POLL_S:
                stop.set()
            await asyncio.sleep(0 if seconds == POLL_S else seconds)

        loop = WorkerLoop(
            queue=SqlJobQueue(self.env.engine),
            files=self.store,
            keys=self.keys,
            clock=clock or SystemClock(),
            sleep=idle,
            handlers={
                **build_handlers(self.vault),
                JOB_PROCESS: processor(self.env.engine, self.vault, lambda _: self.detected[0]),
            },
            new_id=new_id,
            worker_name="second-worker",
        )
        await loop.run(stop)


@pytest.fixture
def files(env: Env, tmp_path: Path) -> Files:
    keys = env.app.state.key_manager.keys
    vault = Vault(tmp_path / "files", keys)
    detected = ["image/png"]
    service = FileService(
        FileParts(
            store=SqlFileStore(env.engine),
            queue=SqlJobQueue(env.engine),
            keys=keys,
            vault=vault,
            clock=SystemClock(),
            new_id=new_id,
            detector=lambda _: detected[0],
        )
    )
    return Files(env, vault, service, detected)


async def conversation(env: Env, user: uuid.UUID) -> uuid.UUID:
    view = await env.chat.conversations.create(
        user, title="about files", sensitivity="SENSITIVE", profile_id=None
    )
    return view.row.id


async def count(env: Env, table: str, column: str, value: uuid.UUID) -> object:
    rows = metadata.tables[table]
    async with env.owner.connect() as conn:
        query = select(func.count()).select_from(rows).where(rows.c[column] == value)
        return (await conn.execute(query)).scalar_one()


async def filled(files: Files) -> tuple[uuid.UUID, uuid.UUID, dict[uuid.UUID, tuple[str, bytes]]]:
    """A conversation with an image, a PDF, a text, OCR text and a question about them."""
    env = files.env
    user = (await env.user()).id
    where = await conversation(env, user)
    ids: list[uuid.UUID] = []
    contents = {
        "image/png": png(),
        "application/pdf": b"%PDF-1.7 synthetic",
        "text/plain": b"a plain text",
    }
    for mime, content in contents.items():
        ids.append(await files.upload(user, where, content, mime))
        await files.work()
    for file_id in ids:
        row = await files.store.file(file_id)
        assert row is not None
        errors = await env.scalar("SELECT string_agg(last_error, ',') FROM jobs")
        assert (row.scan_status, row.parse_status) == ("CLEAN", "COMPLETED"), errors
    env.chat._parts.attachments.vault._root = files.vault._root  # type: ignore[union-attr]
    request = SendRequest(
        key=f"key-{new_id()}", content="write to sara@example.org", attachments=tuple(ids)
    )
    source = await env.chat.send(user, where, request)
    async for _ in source.frames():
        pass
    source.close()
    copies: dict[uuid.UUID, tuple[str, bytes]] = {}
    for file_id in ids:
        for row in (await files.store.file(file_id), *await files.store.derived_files(file_id)):
            assert row is not None
            path = files.vault._root / row.object_key
            copies[row.id] = (row.object_key, path.read_bytes())
    assert len(copies) == 4
    return user, where, copies


async def assert_purged(
    files: Files, where: uuid.UUID, copies: dict[uuid.UUID, tuple[str, bytes]]
) -> None:
    env = files.env
    for table, column in TABLES.items():
        assert await count(env, table, column, where) == 0, table
    for table in ("message_chunks", "attachments", "image_approvals", "documents", "doc_chunks"):
        async with env.owner.connect() as conn:
            query = select(func.count()).select_from(metadata.tables[table])
            assert (await conn.execute(query)).scalar_one() == 0, table
    # No word of it is left in the search (Phase 13: G33 with the lexical index).
    await env.app.state.index.refresh()
    assert env.app.state.index._lexical.groups() == set()
    # The bytes wait for the job; the job removes them.
    assert await env.scalar("SELECT count(*) FROM object_purge_queue") == len(copies)
    await files.work()
    assert await env.scalar("SELECT count(*) FROM object_purge_queue") == 0
    assert [path for path in files.vault._root.rglob("*") if path.is_file()] == []
    # Copies that somebody made before cannot be read with the live keys.
    assert files.keys.ring.unlocked
    for file_id, (key, raw) in copies.items():
        (files.vault._root / key).write_bytes(raw)
        with pytest.raises((VaultError, CryptoError)):
            files.vault.read_bytes(file_id, key)
    events = await env.scalar(
        "SELECT count(*) FROM audit_log WHERE action = 'conversation.purged' AND target = :id",
        id=str(where),
    )
    assert events == 1
    assert (await SqlAuditLog(env.engine, SystemClock()).verify()).ok


async def test_purge_leaves_nothing_behind(files: Files) -> None:
    user, where, copies = await filled(files)
    for file_id, (key, _) in copies.items():
        assert files.vault.read_bytes(file_id, key)
    await files.env.chat.purge_conversation(user, where, user)
    await assert_purged(files, where, copies)
    with pytest.raises(ApiError) as caught:
        await files.env.chat.purge_conversation(user, where, user)
    assert caught.value.status_code == 404


async def test_pfctl_purges_like_the_api(files: Files, capsys: pytest.CaptureFixture[str]) -> None:
    _, where, copies = await filled(files)
    command = ["purge-conversation", "--id", str(where)]
    settings = files.env.settings
    assert await cmd_purge(build_parser().parse_args([*command, "--dry-run"]), settings) == 0
    assert await count(files.env, "conversations", "id", where) == 1
    assert await cmd_purge(build_parser().parse_args(command), settings) == 0
    await assert_purged(files, where, copies)
    assert await cmd_purge(build_parser().parse_args(command), settings) == 1
    assert "no such conversation" in capsys.readouterr().out


async def test_a_killed_worker_leaves_the_image_blocked_and_the_job_returns(
    files: Files, tmp_path: Path
) -> None:
    """CH-6: SIGKILL while OCR runs. The next worker finishes the same job after 5 minutes."""
    env = files.env
    user = (await env.user()).id
    where = await conversation(env, user)
    file_id = await files.upload(user, where, png(), "image/png")
    marker = tmp_path / MARKER
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        str(Path(__file__).with_name("worker_child.py")),
        str(files.vault._root),
        str(marker),
        env={
            **os.environ,
            "PF_DB_NAME": env.settings.db_name,
            "PF_KEK_KEYFILE": str(env.settings.kek_keyfile),
            "PF_PEPPER_FILE": str(env.settings.pepper_file),
            "PF_ENV": "test",
        },
    )
    try:
        async with asyncio.timeout(60):
            while not marker.exists():
                assert child.returncode is None, "the worker ended by itself"
                await asyncio.sleep(0.05)
    finally:
        if child.returncode is None:
            os.kill(child.pid, signal.SIGKILL)
        await child.wait()

    async def blocked() -> None:
        row = await files.store.file(file_id)
        assert row is not None
        assert row.parse_status == "PENDING"
        assert await files.store.derived_files(file_id) == []
        for mode in ("ocr_text", "sanitized"):
            request = SendRequest(
                key=f"key-{new_id()}", content="x", attachments=(file_id,), image_mode=mode
            )
            with pytest.raises(ApiError) as caught:
                await env.chat.send(user, where, request)
            assert (caught.value.status_code, caught.value.code) == (409, "FILE_NOT_READY")

    await blocked()
    # The lock of the dead worker still holds: nobody takes the job yet.
    await files.work()
    await blocked()
    later = FrozenClock(SystemClock().now() + timedelta(seconds=STALE_AFTER_S + 5))
    await files.work(later)
    row = await files.store.file(file_id)
    assert row is not None
    assert (row.scan_status, row.parse_status) == ("CLEAN", "COMPLETED")
    assert len(await files.store.derived_files(file_id)) == 1
    states = await env.scalar(
        "SELECT string_agg(state, ',') FROM jobs WHERE kind = :kind", kind=JOB_PROCESS
    )
    assert states == "DONE"


async def test_the_gallery_lists_own_uploads_of_live_conversations(files: Files) -> None:
    env = files.env
    user = (await env.user()).id
    kept, deleted = await conversation(env, user), await conversation(env, user)
    shown = [await files.upload(user, kept, png(), "image/png") for _ in range(2)]
    await files.upload(user, deleted, png(), "image/png")
    # The worker adds a sanitized copy of every picture; the copies are not uploads.
    await files.work()
    await env.chat.delete_conversation(user, deleted)
    assert [view.id for view in await files.service.uploads(user)] == shown[::-1]
    assert await files.service.uploads(new_id()) == []


async def test_a_signed_address_exists_for_clean_files_only(files: Files) -> None:
    env = files.env
    user = (await env.user()).id
    where = await conversation(env, user)
    file_id = await files.upload(user, where, png(), "image/png")
    with pytest.raises(ApiError) as caught:
        await files.service.download_url(user, file_id)
    assert caught.value.code == "FILE_NOT_READY"
    await files.work()
    assert await files.service.download_url(user, file_id)
    kinds = {JOB_PROCESS, JOB_PURGE, JOB_RECONCILE}
    found = await env.scalar("SELECT string_agg(DISTINCT kind, ',') FROM jobs WHERE state = 'DONE'")
    assert set(str(found).split(",")) <= kinds
