"""Memory (C9, Phase 13 D4): written only by the user, never with a secret."""

from __future__ import annotations

import uuid

import pytest

from app.core.errors import ApiError
from app.services.files.store import JOB_EMBED
from app.services.rag import memory
from tests.rag.conftest import ME, Library

SECRET = "ghp_" + "a1B2c3D4e5F6" * 3


async def test_a_note_is_stored_sealed_and_found(library: Library) -> None:
    view = await library.memory.create(ME, "My sister Ottilie is allergic to walnuts")
    assert b"walnuts" not in view.row.content_enc.blob
    assert [item.content for item in await library.memory.items(ME)] == [view.content]
    assert [job.kind for job in library.queue.jobs.values()] == [JOB_EMBED]
    [found] = await library.find("Is my sister allergic to anything?")
    assert (found.text, found.label) == (view.content, None)


async def test_a_secret_is_refused(library: Library) -> None:
    with pytest.raises(ApiError) as caught:
        await library.memory.create(ME, f"my token is {SECRET}")
    assert (caught.value.status_code, caught.value.code) == (422, "MEMORY_HAS_SECRET")
    assert library.store.items == {}


async def test_a_switched_off_note_is_not_used(library: Library) -> None:
    view = await library.memory.create(ME, "I am allergic to walnuts")
    await library.memory.enable(ME, view.row.id, False)
    assert await library.find("allergic to walnuts") == []
    assert len(library.index) == 0
    await library.memory.enable(ME, view.row.id, True)
    assert len(await library.find("allergic to walnuts")) == 1


async def test_other_users_and_limits(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    view = await library.memory.create(ME, "a note")
    stranger = uuid.uuid4()
    assert await library.memory.items(stranger) == []
    for call in (
        library.memory.delete(stranger, view.row.id),
        library.memory.enable(stranger, view.row.id, False),
    ):
        with pytest.raises(ApiError) as caught:
            await call
        assert caught.value.status_code == 404
    monkeypatch.setattr(memory, "MAX_ITEMS", 1)
    with pytest.raises(ApiError) as caught:
        await library.memory.create(ME, "another note")
    assert caught.value.code == "MEMORY_FULL"
