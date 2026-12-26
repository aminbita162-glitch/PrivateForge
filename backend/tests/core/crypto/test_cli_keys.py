"""pfctl key commands (D2): unlock, init-keys, rekey, keys rotate-kek / rotate-dek."""

from __future__ import annotations

import argparse
import asyncio
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pytest

from app.cli.keys import KeyContext, add_key_commands, run_key_command
from app.cli.main import build_parser
from app.core.config import Settings
from app.core.crypto.aead import KEY_BYTES
from app.core.crypto.keys import derive_kek, read_kek_meta
from app.core.crypto.registry import KeyService, WrongKekError
from app.core.crypto.unlock import UnlockServer
from app.core.errors import ApiError
from tests.core.crypto.fakes import MemoryKeyStore

Prompt = Callable[[str], str]


@dataclass
class Prompts:
    """A scripted prompt source; also records every question."""

    answers: list[str]
    seen: list[str] = field(default_factory=list)

    def __call__(self, question: str) -> str:
        self.seen.append(question)
        return self.answers.pop(0)


@dataclass
class Output:
    lines: list[str] = field(default_factory=list)

    def __call__(self, line: str) -> None:
        self.lines.append(line)


OPERATION = uuid.uuid4()


@dataclass
class Claims:
    """Dual control as the command sees it."""

    error: ApiError | None = None
    spent: list[uuid.UUID] = field(default_factory=list)

    async def __call__(self, _keys: KeyService, operation: uuid.UUID) -> None:
        if self.error is not None:
            raise self.error
        self.spent.append(operation)


def _args(argv: list[str]) -> argparse.Namespace:
    parser = build_parser()
    return parser.parse_args(argv)


def _context(
    settings: Settings,
    store: MemoryKeyStore | None,
    prompt: Prompt,
    out: Callable[[str], None],
) -> KeyContext:
    return KeyContext(settings=settings, store=store, engine=None, prompt=prompt, out=out)


def _settings(
    tmp_path: Path, *, mode: Literal["attended", "unattended"] = "unattended"
) -> Settings:
    return Settings(
        env="test",
        unlock_mode=mode,
        kek_keyfile=(tmp_path / "kek_keyfile") if mode == "unattended" else None,
        kek_meta_file=tmp_path / "kek.meta",
        unlock_socket=tmp_path / "pf" / "unlock.sock",
        kdf_test_params=True,
    )


def _write_keyfile(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


async def test_parser_registers_key_commands() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_key_commands(subparsers)
    assert parser.parse_args(["unlock"]).command == "unlock"
    assert parser.parse_args(["init-keys", "--dry-run"]).dry_run is True
    assert parser.parse_args(["rekey", "--table", "t", "--column", "c"]).table == "t"
    keys = parser.parse_args(["keys", "rotate-kek", "--dry-run"])
    assert keys.command == "keys"
    assert keys.keys_command == "rotate-kek"
    dek = parser.parse_args(["keys", "rotate-dek", "--global", "--dry-run"])
    assert dek.global_dek is True
    with pytest.raises(SystemExit):
        parser.parse_args(["keys", "rotate-dek"])


async def test_unlock_command_over_socket(tmp_path: Path) -> None:
    settings = _settings(tmp_path, mode="attended")
    received: list[bytes] = []

    async def handler(passphrase: bytearray) -> bool:
        received.append(bytes(passphrase))
        return bytes(passphrase) == b"the-secret"

    socket_dir = tmp_path / "pf"
    socket_dir.mkdir(mode=0o700)
    os.chmod(socket_dir, 0o700)
    server = UnlockServer(settings.unlock_socket, handler)
    await server.start()
    try:
        good = Prompts(["the-secret"])
        out = Output()
        context = _context(settings, None, good, out)

        def command(argv: list[str]) -> int:
            return asyncio.run(run_key_command(_args(argv), context))

        def command_bad(argv: list[str]) -> int:
            return asyncio.run(run_key_command(_args(argv), context_bad))

        assert await asyncio.to_thread(command, ["unlock"]) == 0
        assert out.lines == ["pfctl unlock: unlocked"]
        assert received == [b"the-secret"]
        bad = Prompts(["wrong-secret"])
        out_bad = Output()
        context_bad = _context(settings, None, bad, out_bad)
        assert await asyncio.to_thread(command_bad, ["unlock"]) == 1
        assert out_bad.lines == ["pfctl unlock: FAILED (backend stays locked)"]
    finally:
        await server.close()


async def test_init_keys_unattended(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    kek = os.urandom(KEY_BYTES)
    _write_keyfile(settings.kek_keyfile or tmp_path / "kek_keyfile", kek)
    store = MemoryKeyStore()
    out = Output()
    context = _context(settings, store, Prompts([]), out)
    assert await run_key_command(_args(["init-keys"]), context) == 0
    assert out.lines == ["pfctl init-keys: created KEK_CHECK, DEK_GLOBAL, K_AUDIT"]
    rows = await store.registry_rows()
    assert [row.kind for row in rows] == ["KEK_CHECK", "DEK_GLOBAL", "K_AUDIT"]
    # a second run refuses to touch the registry
    out_again = Output()
    context_again = _context(settings, store, Prompts([]), out_again)
    assert await run_key_command(_args(["init-keys"]), context_again) == 1
    assert "FAILED" in out_again.lines[0]


async def test_init_keys_dry_run_writes_nothing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    store = MemoryKeyStore()
    out = Output()
    context = _context(settings, store, Prompts([]), out)
    assert await run_key_command(_args(["init-keys", "--dry-run"]), context) == 0
    assert "dry-run" in out.lines[0]
    assert await store.registry_rows() == []


async def test_init_keys_attended_writes_meta(tmp_path: Path) -> None:
    settings = _settings(tmp_path, mode="attended")
    store = MemoryKeyStore()
    prompts = Prompts(["new secret", "new secret"])
    out = Output()
    context = _context(settings, store, prompts, out)
    assert await run_key_command(_args(["init-keys"]), context) == 0
    assert settings.kek_meta_file is not None
    entries = read_kek_meta(settings.kek_meta_file, allow_test_params=True)
    assert list(entries) == [1]
    rows = await store.registry_rows()
    assert len(rows) == 3
    # the passphrase really opens the registry
    service = KeyService(store)
    derived = derive_kek(b"new secret", salt=entries[1].salt, params=entries[1].params)
    assert await service.unlock(derived) == 1


async def test_init_keys_attended_refuses_differing_passphrases(tmp_path: Path) -> None:
    settings = _settings(tmp_path, mode="attended")
    store = MemoryKeyStore()
    prompts = Prompts(["first", "second"])
    out = Output()
    context = _context(settings, store, prompts, out)
    assert await run_key_command(_args(["init-keys"]), context) == 1
    assert "differ" in out.lines[0]
    assert await store.registry_rows() == []


async def test_init_keys_attended_refuses_existing_registry(tmp_path: Path) -> None:
    settings = _settings(tmp_path, mode="attended")
    store = MemoryKeyStore()
    service = KeyService(store)
    await service.initialize(os.urandom(KEY_BYTES))
    prompts = Prompts(["x"])
    out = Output()
    context = _context(settings, store, prompts, out)
    assert await run_key_command(_args(["init-keys"]), context) == 1
    assert "not empty" in out.lines[0]


async def test_rotate_kek_unattended_with_new_keyfile(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    old_kek = os.urandom(KEY_BYTES)
    new_kek = os.urandom(KEY_BYTES)
    _write_keyfile(settings.kek_keyfile or tmp_path / "kek_keyfile", old_kek)
    new_file = _write_keyfile(tmp_path / "new_kek_keyfile", new_kek)
    store = MemoryKeyStore()
    service = KeyService(store)
    await service.initialize(old_kek)
    conversation = uuid.uuid4()
    await service.unlock(bytearray(old_kek))
    await service.conversation_dek(conversation)
    service.lock()

    out = Output()
    context = _context(settings, store, Prompts([]), out)
    argv = ["keys", "rotate-kek", "--new-keyfile", str(new_file)]
    # Class C2: without an authorized operation nothing happens.
    assert await run_key_command(_args(argv), context) == 1
    assert "--operation is required" in out.lines.pop()
    claims = Claims()
    context.claim = claims
    argv += ["--operation", str(OPERATION)]
    claims.error = ApiError(409, "COOLDOWN_ACTIVE")
    assert await run_key_command(_args(argv), context) == 1
    assert "not authorized: COOLDOWN_ACTIVE" in out.lines.pop()
    assert [row.kek_id for row in await store.registry_rows()] == [1, 1, 1]
    claims.error = None
    assert await run_key_command(_args(argv), context) == 0
    assert claims.spent == [OPERATION]
    assert "kek_id 1 -> 2" in out.lines[0]
    rows = await store.registry_rows()
    assert [row.kek_id for row in rows if not row.retired] == [2, 2, 2]
    assert [row.kek_id for row in rows if row.kind == "KEK_CHECK"] == [1, 2]
    # the new keyfile opens it, the old one does not
    fresh = KeyService(store)
    assert await fresh.unlock(bytearray(new_kek)) == 2
    stale = KeyService(store)
    with pytest.raises(WrongKekError):
        await stale.unlock(bytearray(old_kek))


async def test_rotate_kek_dry_run_reports_the_plan(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    kek = os.urandom(KEY_BYTES)
    _write_keyfile(settings.kek_keyfile or tmp_path / "kek_keyfile", kek)
    store = MemoryKeyStore()
    service = KeyService(store)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    service.lock()
    out = Output()
    context = _context(settings, store, Prompts([]), out)
    assert await run_key_command(_args(["keys", "rotate-kek", "--dry-run"]), context) == 0
    assert "dry-run: would re-wrap" in out.lines[0]
    rows = await store.registry_rows()
    assert [row.kek_id for row in rows] == [1, 1, 1]


async def test_rotate_kek_attended_rewrites_meta(tmp_path: Path) -> None:
    settings = _settings(tmp_path, mode="attended")
    store = MemoryKeyStore()
    prompts = Prompts(["first secret", "first secret"])
    out = Output()
    context = _context(settings, store, prompts, out)
    assert await run_key_command(_args(["init-keys"]), context) == 0
    prompts_rotate = Prompts(["first secret", "second secret", "second secret"])
    out_rotate = Output()
    context_rotate = _context(settings, store, prompts_rotate, out_rotate)
    context_rotate.claim = Claims()
    argv = ["keys", "rotate-kek", "--operation", str(OPERATION)]
    assert await run_key_command(_args(argv), context_rotate) == 0
    assert "kek_id 1 -> 2" in out_rotate.lines[0]
    assert settings.kek_meta_file is not None
    entries = read_kek_meta(settings.kek_meta_file, allow_test_params=True)
    assert list(entries) == [2]  # only the new generation remains
    service = KeyService(store)
    derived = derive_kek(b"second secret", salt=entries[2].salt, params=entries[2].params)
    assert await service.unlock(derived) == 2


async def test_rotate_dek_needs_the_database(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _write_keyfile(settings.kek_keyfile or tmp_path / "kek_keyfile", os.urandom(KEY_BYTES))
    store = MemoryKeyStore()
    out = Output()
    context = _context(settings, store, Prompts([]), out)
    result = await run_key_command(_args(["keys", "rotate-dek", "--global", "--dry-run"]), context)
    assert result == 1
    assert "database engine unavailable" in out.lines[0]


async def test_rekey_needs_the_database(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    store = MemoryKeyStore()
    out = Output()
    context = _context(settings, store, Prompts([]), out)
    argv = ["rekey", "--table", "conversations", "--column", "title_enc", "--dry-run"]
    assert await run_key_command(_args(argv), context) == 1
    assert "database engine unavailable" in out.lines[0]


async def test_commands_without_a_store_fail_safely(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _write_keyfile(settings.kek_keyfile or tmp_path / "kek_keyfile", os.urandom(KEY_BYTES))
    out = Output()
    context = _context(settings, None, Prompts([]), out)
    assert await run_key_command(_args(["init-keys"]), context) == 1
    assert "database unavailable" in out.lines[0]


async def test_check_proves_a_kek(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    kek = os.urandom(KEY_BYTES)
    keyfile = _write_keyfile(tmp_path / "kek_keyfile", kek)
    store = MemoryKeyStore()
    await KeyService(store).initialize(kek)
    out = Output()
    context = _context(settings, store, Prompts([]), out)
    assert await run_key_command(_args(["keys", "check"]), context) == 0
    assert "opens the key registry (kek_id 1)" in out.lines[-1]
    keyfile.write_bytes(os.urandom(KEY_BYTES))
    assert await run_key_command(_args(["keys", "check"]), context) == 1
    assert "WrongKekError" in out.lines[-1]
