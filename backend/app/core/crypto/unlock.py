"""Unlock (C3, D2): attended unix-socket server, unattended keyfile, key state.

Attended: the backend starts LOCKED and listens on PF_UNLOCK_SOCKET
(/run/pf/unlock.sock on a tmpfs, mode 0600, parent directory 0700 owned by the
backend user). pfctl unlock sends one frame [len:4B][passphrase] and receives
OK or FAIL - no reason, no echo. The passphrase is never logged; its buffer is
overwritten after the KEK is derived.

Unattended: the KEK is the raw 32 bytes of the kek_keyfile secret, loaded at
startup. Any failure leaves the backend LOCKED (fail-closed, P1) with a reason
code in the log only.
"""

from __future__ import annotations

import asyncio
import os
import socket
import stat
import struct
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Final, Literal

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.core.crypto.aead import CryptoError
from app.core.crypto.keys import (
    MAX_PASSPHRASE_BYTES,
    KekMetaError,
    derive_kek,
    kek_from_keyfile,
    read_kek_meta,
    read_keyfile,
    zeroize,
)
from app.core.crypto.registry import KeyService, NotInitializedError, WrongKekError

SOCKET_MODE: Final = 0o600
REPLY_OK: Final = b"OK\n"
REPLY_FAIL: Final = b"FAIL\n"
#: How long a client may take to send its frame.
READ_TIMEOUT_S: Final = 10.0
_LENGTH: Final = struct.Struct(">I")

log = structlog.get_logger("app.crypto")

KeyStateName = Literal["locked", "unlocked"]


class UnlockSocketError(CryptoError):
    """The unlock socket cannot be created safely."""


def failure_reason(exc: BaseException) -> str:
    """Reason code for logs (never a message, path or value)."""
    if isinstance(exc, WrongKekError):
        return "WRONG_KEK"
    if isinstance(exc, NotInitializedError):
        return "NOT_INITIALIZED"
    if isinstance(exc, KekMetaError):
        return "KEK_META"
    if isinstance(exc, SQLAlchemyError | OSError):
        return "DB_UNAVAILABLE"
    return "KEY_MATERIAL"


async def kek_for_passphrase(
    keys: KeyService,
    passphrase: bytearray,
    *,
    meta_file: Path,
    keyfile: Path | None,
    allow_test_params: bool,
) -> bytearray:
    """Derive the KEK for the active KEK check row (attended mode, C3)."""
    rows = await keys.store.registry_rows()
    active = KeyService.active_check_ids(rows)
    if not active:
        raise NotInitializedError
    meta = read_kek_meta(meta_file, allow_test_params=allow_test_params)
    entry = meta.get(active[-1])
    if entry is None:
        msg = "kek.meta has no entry for the active kek_id"
        raise KekMetaError(msg)
    keyfile_bytes: bytes | None = None
    if entry.keyfile:
        if keyfile is None:
            msg = "kek.meta requires a keyfile"
            raise KekMetaError(msg)
        keyfile_bytes = read_keyfile(keyfile)
    return await asyncio.to_thread(
        derive_kek, passphrase, salt=entry.salt, params=entry.params, keyfile=keyfile_bytes
    )


def check_socket_dir(directory: Path) -> None:
    """The socket directory must exist, be ours, and be closed to group/other."""
    try:
        info = directory.stat()
    except OSError:
        msg = "unlock socket directory missing"
        raise UnlockSocketError(msg) from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        msg = "unlock socket directory must be 0700 and owned by the backend user"
        raise UnlockSocketError(msg)


class UnlockServer:
    """asyncio unix-socket server accepting one passphrase frame per connection."""

    def __init__(self, path: Path, handler: Callable[[bytearray], Awaitable[bool]]) -> None:
        self._path = path
        self._handler = handler
        self._server: asyncio.Server | None = None

    @property
    def path(self) -> Path:
        return self._path

    async def start(self) -> None:
        check_socket_dir(self._path.parent)
        if self._path.is_socket():
            self._path.unlink()
        elif self._path.exists():
            msg = "unlock socket path is occupied"
            raise UnlockSocketError(msg)
        self._server = await asyncio.start_unix_server(self._handle, path=str(self._path))
        os.chmod(self._path, SOCKET_MODE)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self._path.is_socket():
            self._path.unlink()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        buffer = bytearray()
        ok = False
        try:
            header = await asyncio.wait_for(reader.readexactly(_LENGTH.size), READ_TIMEOUT_S)
            (length,) = _LENGTH.unpack(header)
            if 1 <= length <= MAX_PASSPHRASE_BYTES:
                buffer = bytearray(
                    await asyncio.wait_for(reader.readexactly(length), READ_TIMEOUT_S)
                )
                ok = await self._handler(buffer)
        except (TimeoutError, asyncio.IncompleteReadError, ConnectionError):
            ok = False
        finally:
            zeroize(buffer)
        try:
            writer.write(REPLY_OK if ok else REPLY_FAIL)
            await writer.drain()
        except ConnectionError:
            log.warning("keys.unlock_reply_failed")
        finally:
            writer.close()


def send_passphrase(path: Path, passphrase: bytearray, *, timeout_s: float = 120.0) -> bool:
    """pfctl unlock client: one frame, True if the backend answered OK."""
    if not 1 <= len(passphrase) <= MAX_PASSPHRASE_BYTES:
        return False
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout_s)
        client.connect(str(path))
        client.sendall(_LENGTH.pack(len(passphrase)) + bytes(passphrase))
        reply = bytearray()
        while len(reply) < len(REPLY_FAIL):
            piece = client.recv(16)
            if not piece:
                break
            reply += piece
    return bytes(reply) == REPLY_OK


class KeyManager:
    """Owns the KeyService for the process and exposes locked/unlocked (DEV-5)."""

    def __init__(self, keys: KeyService | None, settings: Settings) -> None:
        self.keys = keys
        self._mode = settings.unlock_mode
        self._keyfile = settings.kek_keyfile
        self._meta_file = settings.kek_meta_file
        self._allow_test_params = settings.kdf_test_params
        #: Called after every unlock (audit event); when it fails the keys are locked again.
        self.on_unlocked: Callable[[], Awaitable[None]] | None = None
        self.server: UnlockServer | None = None
        if keys is not None and settings.unlock_mode == "attended":
            self.server = UnlockServer(settings.unlock_socket, self.unlock_with_passphrase)

    @property
    def state(self) -> KeyStateName:
        return "unlocked" if self.keys is not None and self.keys.unlocked else "locked"

    def is_unlocked(self) -> bool:
        return self.state == "unlocked"

    async def start(self) -> None:
        """Unattended: load the keyfile KEK. Attended: open the unlock socket."""
        if self.keys is None:
            log.warning("keys.unavailable", reason="DB_UNAVAILABLE")
            return
        if self.server is not None:
            try:
                await self.server.start()
            except (UnlockSocketError, OSError):
                log.error("keys.unlock_socket_failed", reason="SOCKET")
                return
            log.info("keys.locked", mode="attended")
            return
        await self.unlock_from_keyfile()

    async def _unlock(self, keys: KeyService, kek: bytearray) -> None:
        await keys.unlock(kek)
        if self.on_unlocked is None:
            return
        try:
            await self.on_unlocked()
        except BaseException:
            keys.lock()
            raise

    async def unlock_from_keyfile(self) -> bool:
        if self.keys is None or self._keyfile is None:
            log.warning("keys.unlock_failed", reason="NO_KEYFILE")
            return False
        try:
            kek = kek_from_keyfile(read_keyfile(self._keyfile))
            await self._unlock(self.keys, kek)
        except (CryptoError, SQLAlchemyError, OSError) as exc:
            log.warning("keys.unlock_failed", reason=failure_reason(exc))
            return False
        return True

    async def unlock_with_passphrase(self, passphrase: bytearray) -> bool:
        """Socket handler: derive, verify against KEK_CHECK, load keys."""
        if self.keys is None or self._meta_file is None:
            return False
        try:
            kek = await kek_for_passphrase(
                self.keys,
                passphrase,
                meta_file=self._meta_file,
                keyfile=self._keyfile,
                allow_test_params=self._allow_test_params,
            )
            await self._unlock(self.keys, kek)
        except (CryptoError, SQLAlchemyError, OSError) as exc:
            log.warning("keys.unlock_failed", reason=failure_reason(exc))
            return False
        finally:
            zeroize(passphrase)
        return True

    async def stop(self) -> None:
        """Flush counters, forget keys, close the socket."""
        if self.server is not None:
            await self.server.close()
        if self.keys is not None and self.keys.unlocked:
            try:
                await self.keys.flush_counts(force=True)
            except (SQLAlchemyError, OSError) as exc:
                log.warning("keys.flush_failed", reason=failure_reason(exc))
            finally:
                self.keys.lock()
