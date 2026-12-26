"""The age program as a filter: the plaintext of an export is never on a disk (Phase 16 D4).

An age file ends with a marked chunk, so a stream that stopped early cannot be decrypted as a
whole. That is why a failure must kill the program before its input is closed.
"""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import IO, Final, Protocol

AGE: Final = "/usr/bin/age"
_CHUNK: Final = 64 * 1024


class AgeError(Exception):
    """Wrong key, damaged file or no such program."""


class Cipher(Protocol):
    def encrypt(self, recipient: str, chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]: ...

    def decrypt(self, archive: Path, identity: bytes) -> AbstractContextManager[IO[bytes]]:
        """The plaintext; leaving the context says whether the file was whole."""
        ...


class Age:
    async def encrypt(self, recipient: str, chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """`recipient` was checked by ExportParams, so it is no option of the program."""
        pipe, null = asyncio.subprocess.PIPE, asyncio.subprocess.DEVNULL
        try:
            child = await asyncio.create_subprocess_exec(
                AGE, "-r", recipient, stdin=pipe, stdout=pipe, stderr=null
            )
        except OSError:
            raise AgeError("age cannot be started") from None
        if child.stdin is None or child.stdout is None:
            raise AgeError("age cannot be started")
        feeder = asyncio.create_task(_feed(child, child.stdin, chunks))
        try:
            while data := await child.stdout.read(_CHUNK):
                yield data
            await feeder
            if await child.wait() != 0:
                raise AgeError("age failed")
        finally:
            feeder.cancel()
            if child.returncode is None:
                child.kill()
                await child.wait()

    @contextmanager
    def decrypt(self, archive: Path, identity: bytes) -> Iterator[IO[bytes]]:
        """The identity goes in through a pipe; it is in no file and in no argument."""
        pipe = subprocess.PIPE
        command = [AGE, "--decrypt", "--identity", "-", str(archive)]
        try:
            child = subprocess.Popen(  # noqa: S603 - fixed program; the path is given by the operator
                command, stdin=pipe, stdout=pipe, stderr=subprocess.DEVNULL
            )
        except OSError:
            raise AgeError("age cannot be started") from None
        if child.stdin is None or child.stdout is None:
            raise AgeError("age cannot be started")
        try:
            try:
                child.stdin.write(identity)
                child.stdin.close()
            except BrokenPipeError:
                raise AgeError("wrong key or damaged file") from None
            yield child.stdout
            while child.stdout.read(_CHUNK):
                pass
            if child.wait() != 0:
                raise AgeError("wrong key or damaged file")
        finally:
            child.stdout.close()
            child.kill()
            child.wait()


async def _feed(
    child: asyncio.subprocess.Process, target: asyncio.StreamWriter, chunks: AsyncIterator[bytes]
) -> None:
    try:
        async for chunk in chunks:
            target.write(chunk)
            await target.drain()
    except ConnectionError:
        raise AgeError("age failed") from None
    except BaseException:
        child.kill()
        raise
    target.close()
