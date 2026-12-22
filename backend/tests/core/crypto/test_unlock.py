"""Unlock socket, key manager and the LOCKED gate (C3, D2/D4)."""

from __future__ import annotations

import asyncio
import os
import socket
import stat
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.core.crypto.aead import KEY_BYTES
from app.core.crypto.keys import (
    KekMetaError,
    derive_kek,
    new_meta_entry,
    read_kek_meta,
    write_kek_meta,
)
from app.core.crypto.registry import KeyService, NotInitializedError, WrongKekError
from app.core.crypto.unlock import (
    REPLY_FAIL,
    REPLY_OK,
    KeyManager,
    UnlockServer,
    UnlockSocketError,
    check_socket_dir,
    failure_reason,
    kek_for_passphrase,
    send_passphrase,
)
from tests.core.crypto.conftest import UNIT_PARAMS
from tests.core.crypto.fakes import MemoryKeyStore

PASSPHRASE = b"correct horse battery staple"
Handler = Callable[[bytearray], Awaitable[bool]]


@pytest.fixture
def socket_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "pf"
    directory.mkdir(mode=0o700)
    os.chmod(directory, 0o700)
    return directory


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


async def _right_handler(passphrase: bytearray) -> bool:
    return bytes(passphrase) == b"right"


def test_socket_dir_checks(socket_dir: Path, tmp_path: Path) -> None:
    check_socket_dir(socket_dir)  # 0700 and ours: accepted
    os.chmod(socket_dir, 0o750)
    with pytest.raises(UnlockSocketError):
        check_socket_dir(socket_dir)
    os.chmod(socket_dir, 0o700)
    with pytest.raises(UnlockSocketError):
        check_socket_dir(tmp_path / "missing")


async def test_unlock_socket_is_created_with_mode_0600(socket_dir: Path) -> None:
    server = UnlockServer(socket_dir / "unlock.sock", _right_handler)
    await server.start()
    try:
        path = socket_dir / "unlock.sock"
        assert path.is_socket()
        assert _mode(path) == 0o600
    finally:
        await server.close()
    assert not (socket_dir / "unlock.sock").exists()


async def test_send_passphrase_ok_and_fail(socket_dir: Path) -> None:
    server = UnlockServer(socket_dir / "unlock.sock", _right_handler)
    await server.start()
    try:
        path = socket_dir / "unlock.sock"
        send = asyncio.to_thread
        assert await send(send_passphrase, path, bytearray(b"right")) is True
        assert await send(send_passphrase, path, bytearray(b"wrong")) is False
        assert await send(send_passphrase, path, bytearray(b"")) is False
        assert await send(send_passphrase, path, bytearray(b"x" * 2000)) is False
    finally:
        await server.close()


def _exchange(path: str, frame: bytes, *, half_close: bool = False) -> bytes:
    """One raw client exchange (runs off the event loop that serves the socket)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect(path)
        client.sendall(frame)
        if half_close:
            client.shutdown(socket.SHUT_WR)
        return client.recv(16)


async def test_wire_protocol_answers_without_reason(socket_dir: Path) -> None:
    """The socket replies OK or FAIL only: no reason, no echo (C3)."""
    server = UnlockServer(socket_dir / "unlock.sock", _right_handler)
    await server.start()
    try:
        path = str(socket_dir / "unlock.sock")
        good = len(b"right").to_bytes(4, "big") + b"right"
        bad = len(b"nope").to_bytes(4, "big") + b"nope"
        assert await asyncio.to_thread(_exchange, path, good) == REPLY_OK
        assert await asyncio.to_thread(_exchange, path, bad) == REPLY_FAIL
        truncated = await asyncio.to_thread(_exchange, path, b"\x00\x00", half_close=True)
        assert truncated in (REPLY_FAIL, b"")
    finally:
        await server.close()


def test_failure_reason_codes() -> None:
    assert failure_reason(WrongKekError()) == "WRONG_KEK"
    assert failure_reason(NotInitializedError()) == "NOT_INITIALIZED"
    assert failure_reason(KekMetaError()) == "KEK_META"
    assert failure_reason(OSError()) == "DB_UNAVAILABLE"
    assert failure_reason(SQLAlchemyError("probe")) == "DB_UNAVAILABLE"
    assert failure_reason(ValueError()) == "KEY_MATERIAL"


async def test_kek_for_passphrase_derives_from_meta(store: MemoryKeyStore, tmp_path: Path) -> None:
    meta = tmp_path / "kek.meta"
    write_kek_meta(meta, [new_meta_entry(1, UNIT_PARAMS, keyfile=False)])
    entry = read_kek_meta(meta, allow_test_params=True)[1]
    expected = derive_kek(PASSPHRASE, salt=entry.salt, params=UNIT_PARAMS)
    service = KeyService(store)
    await service.initialize(bytes(expected))  # what pfctl init-keys would store
    derived = await kek_for_passphrase(
        service,
        bytearray(PASSPHRASE),
        meta_file=meta,
        keyfile=None,
        allow_test_params=True,
    )
    assert bytes(derived) == bytes(expected)
    # this KEK really opens the registry check
    assert await service.unlock(derived) == 1


async def test_kek_for_passphrase_refusals(
    store: MemoryKeyStore, kek: bytes, tmp_path: Path
) -> None:
    meta = tmp_path / "kek.meta"
    write_kek_meta(meta, [new_meta_entry(1, UNIT_PARAMS, keyfile=False)])

    empty = KeyService(MemoryKeyStore())
    with pytest.raises(NotInitializedError):
        await kek_for_passphrase(
            empty, bytearray(PASSPHRASE), meta_file=meta, keyfile=None, allow_test_params=True
        )

    service = KeyService(store)
    await service.initialize(kek)
    with pytest.raises(KekMetaError):  # no meta file at all
        await kek_for_passphrase(
            service,
            bytearray(PASSPHRASE),
            meta_file=tmp_path / "missing.meta",
            keyfile=None,
            allow_test_params=True,
        )
    wrong_id = new_meta_entry(5, UNIT_PARAMS, keyfile=False)  # no entry for kek_id 1
    write_kek_meta(meta, [wrong_id])
    with pytest.raises(KekMetaError):
        await kek_for_passphrase(
            service, bytearray(PASSPHRASE), meta_file=meta, keyfile=None, allow_test_params=True
        )
    needs_keyfile = new_meta_entry(1, UNIT_PARAMS, keyfile=True)  # keyfile required
    write_kek_meta(meta, [needs_keyfile])
    with pytest.raises(KekMetaError):
        await kek_for_passphrase(
            service, bytearray(PASSPHRASE), meta_file=meta, keyfile=None, allow_test_params=True
        )


def _keyfile(tmp_path: Path) -> Path:
    path = tmp_path / "kek_keyfile"
    path.write_bytes(os.urandom(KEY_BYTES))
    return path


async def test_key_manager_unattended_unlocks_from_keyfile(tmp_path: Path) -> None:
    store = MemoryKeyStore()
    kek = os.urandom(KEY_BYTES)
    service = KeyService(store)
    await service.initialize(kek)
    path = _keyfile(tmp_path)
    path.write_bytes(kek)  # the secret file holds the raw KEK bytes (C3)
    settings = Settings(env="test", unlock_mode="unattended", kek_keyfile=path)
    manager = KeyManager(KeyService(store), settings)
    assert manager.is_unlocked() is False
    assert await manager.unlock_from_keyfile() is True
    assert manager.is_unlocked() is True
    await manager.stop()
    assert manager.is_unlocked() is False


async def test_key_manager_unattended_fails_closed(tmp_path: Path) -> None:
    store = MemoryKeyStore()
    service = KeyService(store)
    await service.initialize(os.urandom(KEY_BYTES))
    wrong_size = tmp_path / "short_keyfile"
    wrong_size.write_bytes(b"short")
    settings = Settings(env="test", unlock_mode="unattended", kek_keyfile=wrong_size)
    manager = KeyManager(KeyService(store), settings)
    assert await manager.unlock_from_keyfile() is False
    assert manager.state == "locked"
    settings_missing = Settings(env="test", unlock_mode="unattended")
    manager_missing = KeyManager(KeyService(store), settings_missing)
    assert await manager_missing.unlock_from_keyfile() is False
    assert manager_missing.state == "locked"


async def test_key_manager_without_store_stays_locked() -> None:
    manager = KeyManager(None, Settings(env="test"))
    await manager.start()
    assert manager.state == "locked"
    await manager.stop()


async def test_key_manager_attended_opens_socket_and_unlocks(
    store: MemoryKeyStore, tmp_path: Path, socket_dir: Path
) -> None:
    """Attended mode: LOCKED until pfctl unlock sends the right passphrase."""
    kek = os.urandom(KEY_BYTES)
    service = KeyService(store)
    await service.initialize(kek)
    meta = tmp_path / "kek.meta"
    entry = new_meta_entry(1, UNIT_PARAMS, keyfile=False)
    write_kek_meta(meta, [entry])
    derived = derive_kek(PASSPHRASE, salt=entry.salt, params=UNIT_PARAMS)
    # re-initialize the registry with the derived KEK (what pfctl init-keys would do)
    store._registry = []  # fault injection: rebuild the registry for the derived KEK
    await service.initialize(bytes(derived))
    settings = Settings(
        env="test",
        unlock_mode="attended",
        kek_meta_file=meta,
        unlock_socket=socket_dir / "unlock.sock",
        kdf_test_params=True,
    )
    manager = KeyManager(service, settings)
    await manager.start()
    try:
        socket_path = socket_dir / "unlock.sock"
        assert manager.is_unlocked() is False
        wrong = await asyncio.to_thread(send_passphrase, socket_path, bytearray(b"wrong"))
        assert wrong is False
        assert manager.is_unlocked() is False
        good = await asyncio.to_thread(send_passphrase, socket_path, bytearray(PASSPHRASE))
        assert good is True
        assert manager.is_unlocked() is True
    finally:
        await manager.stop()
    assert manager.is_unlocked() is False
    assert not (socket_dir / "unlock.sock").exists()
