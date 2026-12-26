"""Export and import on a real PostgreSQL (Phase 16 D8): purge everything, then get it back.

The cipher is replaced here; the real age program is in the image (tests/net/age_image_check.py)
and in the restore drill.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import IO

import pytest
import pytest_asyncio

from app.core.clock import SystemClock
from app.core.crypto.registry import KeyService
from app.db.exportstore import export_parts
from app.db.filestore import SqlDocumentStore, SqlFileStore, SqlJobQueue
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.export.importer import Importer
from app.services.export.service import Exporter
from app.services.files.jobs import JobSender
from app.services.files.service import FileParts, FileService
from app.services.files.vault import Vault
from chat_env import Env, running_env


class PlainCipher:
    async def encrypt(self, recipient: str, chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        del recipient
        async for chunk in chunks:
            yield chunk

    @contextmanager
    def decrypt(self, archive: Path, identity: bytes) -> Iterator[IO[bytes]]:
        del identity
        yield BytesIO(archive.read_bytes())


@pytest_asyncio.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as running:
        files = running.app.state.files
        vault = Vault(tmp_path / "files", running.app.state.key_manager.keys)
        files._parts = replace(files._parts, vault=vault, detector=lambda _: "text/plain")
        yield running


async def test_purge_and_restore(env: Env, tmp_path: Path) -> None:
    user = (await env.user()).id
    state, clock = env.app.state, SystemClock()
    project = (await state.projects.create(user, {"name": "Garden", "instructions": "Be kind"})).row
    document = await state.projects.add_document(user, project.id, "roses.txt", b"roses are red")
    note = await state.memory.create(user, "likes tea")
    view = await env.chat.conversations.create(
        user, title="Falcon", sensitivity=None, profile_id=None, project_id=project.id
    )
    where = view.row.id
    attached = await state.files.upload(
        user_id=user, conversation_id=where, original_name="plan.txt", content=b"a plan"
    )
    # As the worker leaves them.
    await env.as_owner("UPDATE files SET scan_status = 'CLEAN', parse_status = 'DONE'")
    request = SendRequest(key=f"key-{uuid.uuid4()}", content="What grows here?")
    source = await env.chat.send(user, where, request)
    async for _ in source.frames():
        pass
    source.close()
    tree = await env.chat.conversations.tree(user, where)
    link = "INSERT INTO attachments (message_id, file_id) VALUES ('{}', '{}')"
    await env.as_owner(link.format(tree[0].row.id, attached.id))

    keys = state.key_manager.keys
    assert isinstance(keys, KeyService)
    parts = export_parts(env.engine, clock, keys, tmp_path / "files")
    exporter = Exporter(parts, PlainCipher())
    path = tmp_path / "export"
    stream = exporter.encrypted(user, "age1synthetic", user)
    path.write_bytes(b"".join([chunk async for chunk in stream]))

    purger = state.content_purger
    await env.chat.purge_everything(lambda: purger.purge(user, user))
    assert await env.scalar("SELECT count(*) FROM messages") == 0

    queue = SqlJobQueue(env.engine)
    service = FileService(
        FileParts(
            store=SqlFileStore(env.engine),
            queue=queue,
            keys=keys,
            vault=parts.vault,
            clock=clock,
            new_id=new_id,
            detector=lambda _: "text/plain",
        )
    )
    jobs = JobSender(queue, keys, clock, new_id)
    importer = Importer(parts, service, SqlDocumentStore(env.engine), jobs, PlainCipher())
    report = await importer.run(user, path, b"")
    assert (report.kept, report.refused, report.foreign) == ({}, [], [])

    restored = await env.chat.conversations.get(user, where)
    assert (restored.title, restored.row.project_id) == ("Falcon", project.id)
    assert restored.row.active_leaf_id == tree[-1].row.id
    after = await env.chat.conversations.tree(user, where)
    assert [(m.row.id, m.content, m.row.status) for m in after] == [
        (m.row.id, m.content, m.row.status) for m in tree
    ]
    assert await parts.chat.attachments(where) == {tree[0].row.id: [attached.id]}
    [back] = await state.projects.documents(user)
    assert (back.row.id, back.row.project_id) == (document.row.id, project.id)
    [item] = await state.memory.items(user)
    assert (item.row.id, item.content) == (note.row.id, "likes tea")
    [again] = await state.projects.all(user)
    assert (again.name, again.instructions) == ("Garden", "Be kind")
    row = await SqlFileStore(env.engine).file(attached.id)
    assert row is not None
    assert parts.vault.read_bytes(row.id, row.object_key) == b"a plan"

    # A second run finds everything.
    report = await importer.run(user, path, b"")
    assert report.added == {}
    assert await env.scalar("SELECT count(*) FROM attachments") == 1
