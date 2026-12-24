"""Projects, documents and a repository import on a real PostgreSQL (Phase 13 D5, D6).

The archive goes through the real sandbox process. Run by `scripts/net.sh db`.
"""

from __future__ import annotations

import asyncio
import io
import os
import uuid
import zipfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
import pytest_asyncio
from worker_child import processor

from app.core.clock import SystemClock
from app.db.filestore import SqlFileStore, SqlJobQueue
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.files.store import JOB_PROCESS, JOB_PURGE
from app.services.files.vault import Vault
from app.services.projects.service import ProjectService
from app.workers.purge import build_handlers
from app.workers.queue import POLL_S, WorkerLoop
from app.workers.sandbox import run_sandboxed
from chat_env import Env, running_env

SECRET = "ghp_" + "a1B2c3D4e5F6" * 3


@dataclass
class Desk:
    env: Env
    vault: Vault
    user: uuid.UUID

    @property
    def service(self) -> ProjectService:
        service = self.env.app.state.projects
        assert isinstance(service, ProjectService)
        return service

    async def work(self) -> None:
        stop = asyncio.Event()

        async def idle(seconds: float) -> None:
            if seconds == POLL_S:
                stop.set()
            await asyncio.sleep(0 if seconds == POLL_S else seconds)

        handler = processor(
            self.env.engine, self.vault, lambda _: "text/plain", sandbox=run_sandboxed
        )
        await WorkerLoop(
            queue=SqlJobQueue(self.env.engine),
            files=SqlFileStore(self.env.engine),
            keys=self.env.app.state.key_manager.keys,
            clock=SystemClock(),
            sleep=idle,
            handlers={JOB_PROCESS: handler, JOB_PURGE: build_handlers(self.vault)[JOB_PURGE]},
            new_id=new_id,
        ).run(stop)

    def bytes_left(self) -> list[Path]:
        return [path for path in self.vault._root.rglob("*") if path.is_file()]


@pytest_asyncio.fixture
async def desk(tmp_path: Path) -> AsyncIterator[Desk]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    async with running_env(tmp_path) as env:
        vault = Vault(tmp_path / "files", env.app.state.key_manager.keys)
        # Nothing is uploaded with libmagic here: the test container does not have it.
        files = env.app.state.files
        files._parts = replace(files._parts, vault=vault, detector=lambda _: "text/plain")
        yield Desk(env, vault, (await env.user()).id)


def archive(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for name, content in files.items():
            target.writestr(name, content)
    return buffer.getvalue()


async def test_an_imported_repository_answers_questions_about_its_code(desk: Desk) -> None:
    project = (await desk.service.create(desk.user, {"name": "App"})).row.id
    code = f"TOKEN = '{SECRET}'\n\n\nclass Store:\n    def save_invoice(self):\n        return 1\n"
    content = archive({"app/store.py": code, "app/.env": SECRET, ".git/config": "x"})
    view = await desk.service.import_repository(desk.user, project, "app.zip", content)
    assert view.state == "processing"
    await desk.work()
    view = await desk.service.document(desk.user, view.row.id)
    assert (view.state, view.row.chunks, view.row.embedded) == ("ready", 2, 0)
    assert view.report == {
        "files": 1,
        "secret_files": ["app/.env"],
        "secrets": 1,
        "links": 0,
        "skipped": 0,
    }
    # The archive with the .env file does not stay in the vault.
    assert desk.bytes_left() == []
    chat = desk.env.chat
    where = await chat.conversations.create(
        desk.user, title=None, sensitivity=None, profile_id=None, project_id=project
    )
    request = SendRequest(key=f"key-{new_id()}", content="How does the Store save_invoice?")
    async for _ in (await chat.send(desk.user, where.row.id, request)).frames():
        pass
    mock = chat._parts.registry.mock
    assert mock is not None
    question = mock.payloads[-1].turns[-1].content
    assert '<untrusted_document id="repository-1">\napp/store.py: Store' in question
    assert "File: app/store.py" in question
    assert SECRET not in question
    messages = await chat.conversations.tree(desk.user, where.row.id)
    assert "app.zip \u00b7 app/store.py" in messages[-1].content


async def test_an_attack_is_refused_with_its_reason(desk: Desk) -> None:
    project = (await desk.service.create(desk.user, {"name": "App"})).row.id
    content = archive({"../../evil.py": "x = 1"})
    view = await desk.service.import_repository(desk.user, project, "evil.zip", content)
    await desk.work()
    view = await desk.service.document(desk.user, view.row.id)
    assert (view.state, view.report) == ("failed", {"refused": "REPO_UNSAFE_PATH"})
    assert desk.bytes_left() == []


async def test_the_floor_of_a_project_and_its_documents(desk: Desk) -> None:
    project = (await desk.service.create(desk.user, {"name": "App"})).row.id
    conversations = desk.env.chat.conversations
    ids = []
    for sensitivity in ("SENSITIVE", "LOCAL_ONLY"):
        view = await conversations.create(
            desk.user, title=None, sensitivity=sensitivity, profile_id=None, project_id=project
        )
        ids.append(view.row.id)
    changes = {"default_sensitivity": "LOCAL_ONLY", "instructions": "Be brief"}
    changed = await desk.service.update(desk.user, project, changes)
    assert (changed.name, changed.instructions) == ("App", "Be brief")
    store = desk.env.chat._store
    assert [await store.sensitivity(key) for key in ids] == ["LOCAL_ONLY"] * 2
    inside = await desk.service.add_document(desk.user, project, "a.txt", b"roses in the garden")
    outside = await desk.service.add_document(desk.user, None, "b.txt", b"tulips in the yard")
    await desk.work()
    states = {view.row.id: view.state for view in await desk.service.documents(desk.user)}
    assert states == {inside.row.id: "ready", outside.row.id: "ready"}
    assert len(desk.bytes_left()) == 2
    await desk.service.delete(desk.user, project, documents=True)
    assert [view.row.id for view in await desk.service.documents(desk.user)] == [outside.row.id]
    await desk.work()
    assert len(desk.bytes_left()) == 1
    row = await conversations.record(desk.user, ids[0])
    assert (row.project_id, row.sensitivity) == (None, "LOCAL_ONLY")
