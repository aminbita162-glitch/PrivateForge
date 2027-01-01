"""FileService tests (C8 D1): quarantine upload, job enqueue, URLs, delete."""

from __future__ import annotations

import dataclasses
import errno
import io
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from PIL import Image

from app.core.clock import FrozenClock
from app.core.crypto.columns import EncryptedJSON, EncryptedText
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.files.service import FileParts, FileService
from app.services.files.store import JOB_PROCESS
from app.services.files.vault import Vault
from tests.core.crypto.fakes import MemoryKeyStore
from tests.files.fakes import MemoryFileStore, MemoryJobQueue, process_job

USER = uuid.uuid4()


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()


@pytest.fixture
def parts(keys: KeyService, tmp_path: Path, clock: FrozenClock) -> FileParts:
    counter = iter(range(1, 1000))
    return FileParts(
        store=MemoryFileStore(),
        queue=MemoryJobQueue(),
        keys=keys,
        vault=Vault(tmp_path, keys),
        clock=clock,
        new_id=lambda: uuid.UUID(int=next(counter)),
        detector=lambda head: "image/png",
    )


def png_bytes() -> bytes:
    image = Image.new("RGB", (24, 12), color=(40, 50, 60))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


async def test_upload_quarantines_and_enqueues(parts: FileParts) -> None:
    service = FileService(parts)
    view = await service.upload(
        user_id=USER, conversation_id=None, original_name="screen.png", content=png_bytes()
    )
    assert (view.scan_status, view.parse_status) == ("PENDING", "PENDING")
    assert view.original_name == "screen.png"
    store = parts.store
    assert isinstance(store, MemoryFileStore)
    queue = parts.queue
    assert isinstance(queue, MemoryJobQueue)
    row = store.rows[view.id]
    assert row.object_key.startswith("q/")
    assert parts.vault.exists(row.object_key)
    assert row.mime == "image/png"
    # the name column is sealed: the stored value is not the plaintext
    sealed_value = store.rows[view.id].original_name_enc
    assert sealed_value is not None
    assert b"screen.png" not in sealed_value.blob
    assert (
        EncryptedText.open(
            parts.keys,
            table="files",
            column="original_name_enc",
            row_id=view.id,
            sealed=sealed_value,
        )
        == "screen.png"
    )
    assert await queue.queue_depth((JOB_PROCESS,)) == 1
    # the job payload names the file
    job_id, sealed_payload = process_job(queue)
    payload = EncryptedJSON.open(
        parts.keys, table="jobs", column="payload_enc", row_id=job_id, sealed=sealed_payload
    )
    assert payload == {"file_id": str(view.id)}


async def test_upload_conversation_scope_uses_conversation_key(
    parts: FileParts, keys: KeyService
) -> None:
    service = FileService(parts)
    conversation = uuid.uuid4()
    dek_id = await keys.conversation_dek(conversation)
    with pytest.raises(ApiError) as caught:
        await service.upload(
            user_id=USER,
            conversation_id=conversation,
            original_name="shot.png",
            content=png_bytes(),
        )
    assert caught.value.status_code == 404, "somebody else's conversation"
    store = parts.store
    assert isinstance(store, MemoryFileStore)
    store.conversations.add((USER, conversation))
    view = await service.upload(
        user_id=USER,
        conversation_id=conversation,
        original_name="shot.png",
        content=png_bytes(),
    )
    row = store.rows[view.id]
    assert row.key_scope == "conversation"
    # the sealed name header names the conversation DEK
    assert row.original_name_enc is not None
    assert row.original_name_enc.dek_id == dek_id


async def test_upload_refuses_a_spoofed_type(parts: FileParts) -> None:
    dosexec_parts = dataclasses.replace(parts, detector=lambda head: "application/x-dosexec")
    service = FileService(dosexec_parts)
    with pytest.raises(ApiError) as caught:
        await service.upload(
            user_id=USER, conversation_id=None, original_name="innocent.png", content=b"MZ\x90"
        )
    assert caught.value.code == "FILE_TYPE_REJECTED"


async def test_download_needs_a_clean_promoted_file(parts: FileParts) -> None:
    service = FileService(parts)
    view = await service.upload(
        user_id=USER, conversation_id=None, original_name="a.png", content=png_bytes()
    )
    with pytest.raises(ApiError) as caught:
        await service.download_url(USER, view.id)
    assert caught.value.code == "FILE_NOT_READY"


async def test_download_url_and_stream(parts: FileParts, clock: FrozenClock) -> None:
    service = FileService(parts)
    content = png_bytes()
    view = await service.upload(
        user_id=USER, conversation_id=None, original_name="a.png", content=content
    )
    store = parts.store
    assert isinstance(store, MemoryFileStore)
    # the worker would promote: simulate the vault and row transition
    row = store.rows[view.id]
    new_key = parts.vault.promote(row.object_key)
    assert new_key is not None
    assert await store.promote_object_key(view.id, row.object_key, new_key)
    url = await service.download_url(USER, view.id)
    parsed = urlparse(url)
    assert parsed.path == f"/api/v1/files/{view.id}/download"
    query = parse_qs(parsed.query)
    record, stream = await service.open_download(
        USER, view.id, exp=int(query["exp"][0]), token=query["token"][0]
    )
    assert b"".join(stream) == content
    assert record.id == view.id
    # single use
    with pytest.raises(ApiError) as caught:
        await service.open_download(
            USER, view.id, exp=int(query["exp"][0]), token=query["token"][0]
        )
    assert caught.value.code == "URL_SIGNATURE_REJECTED"


async def test_delete_refuses_attached_files_and_cleans_derived(parts: FileParts) -> None:
    service = FileService(parts)
    view = await service.upload(
        user_id=USER, conversation_id=None, original_name="a.png", content=png_bytes()
    )
    store = parts.store
    assert isinstance(store, MemoryFileStore)
    store.attached_ids.add(view.id)
    with pytest.raises(ApiError) as caught:
        await service.delete(USER, view.id)
    assert caught.value.code == "FILE_IN_USE"
    store.attached_ids.discard(view.id)
    # a derived sanitized file goes first (its bytes reach the purge queue)
    derived = dataclasses.replace(store.rows[view.id], id=uuid.UUID(int=777), derived_from=view.id)
    await store.insert_file(derived)
    await service.delete(USER, view.id)
    assert view.id not in store.rows
    assert derived.id not in store.rows
    queue = parts.queue
    assert isinstance(queue, MemoryJobQueue)
    # the purger was woken for the bytes of both rows
    assert await queue.queue_depth(("object.purge",)) == 1


async def test_uploads_are_listed_newest_first(parts: FileParts, clock: FrozenClock) -> None:
    service = FileService(parts)
    for name in ("old.png", "new.png"):
        await service.upload(
            user_id=USER, conversation_id=None, original_name=name, content=png_bytes()
        )
        clock.advance(1)
    store = parts.store
    assert isinstance(store, MemoryFileStore)
    first = next(iter(store.rows.values()))
    await store.insert_file(
        dataclasses.replace(first, id=uuid.UUID(int=777), derived_from=first.id)
    )
    assert [view.original_name for view in await service.uploads(USER)] == ["new.png", "old.png"]
    assert await service.uploads(uuid.uuid4()) == []


async def test_delete_of_another_user_is_not_found(parts: FileParts) -> None:
    service = FileService(parts)
    view = await service.upload(
        user_id=USER, conversation_id=None, original_name="a.png", content=png_bytes()
    )
    with pytest.raises(ApiError) as caught:
        await service.delete(uuid.uuid4(), view.id)
    assert caught.value.status_code == 404


@pytest.mark.parametrize(
    ("code", "status", "name"),
    [(errno.ENOSPC, 507, "INSUFFICIENT_STORAGE"), (errno.EIO, 503, "SERVICE_UNAVAILABLE")],
)
async def test_an_upload_to_a_failing_volume_leaves_no_row_and_no_job(
    parts: FileParts, monkeypatch: pytest.MonkeyPatch, code: int, status: int, name: str
) -> None:
    def broken(_: int) -> None:
        raise OSError(code, "synthetic")

    monkeypatch.setattr("app.services.files.vault.os.fsync", broken)
    with pytest.raises(ApiError) as caught:
        await FileService(parts).upload(
            user_id=USER, conversation_id=None, original_name="a.png", content=png_bytes()
        )
    assert (caught.value.status_code, caught.value.code) == (status, name)
    assert isinstance(parts.store, MemoryFileStore)
    assert isinstance(parts.queue, MemoryJobQueue)
    assert (parts.store.rows, parts.queue.jobs) == ({}, {})
