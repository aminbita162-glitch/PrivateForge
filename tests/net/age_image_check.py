"""The age program of the backend image as the export uses it (Phase 16 D4).

Run by `scripts/net.sh db` inside pf-backend:local without a network. The key is made here and
lives as long as the container.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path

from app.services.export.age import Age, AgeError

PLAIN = b"synthetic " * 50_000


def keygen() -> tuple[bytes, str]:
    made = subprocess.run(["/usr/bin/age-keygen"], capture_output=True, check=True)
    identity = made.stdout
    public = subprocess.run(
        ["/usr/bin/age-keygen", "-y"], input=identity, capture_output=True, check=True
    )
    return identity, public.stdout.decode().strip()


async def source(fail: bool = False) -> AsyncIterator[bytes]:
    for start in range(0, len(PLAIN), 7_000):
        yield PLAIN[start : start + 7_000]
    if fail:
        raise RuntimeError("the source broke")


async def encrypted(recipient: str, *, fail: bool = False) -> bytes:
    parts: list[bytes] = []
    try:
        async for chunk in Age().encrypt(recipient, source(fail)):
            parts.append(chunk)
    except RuntimeError:
        if not fail:
            raise
    return b"".join(parts)


def decrypted(path: Path, identity: bytes) -> bytes:
    with Age().decrypt(path, identity) as stream:
        return stream.read()


def refused(name: str, call: Callable[[], object]) -> None:
    try:
        call()
    except AgeError:
        sys.stdout.write(f"PASS: age_image_check: {name}\n")
        return
    sys.exit(f"FAIL: age_image_check: {name} was accepted")


def main() -> None:
    identity, recipient = keygen()
    other, _ = keygen()
    path = Path(tempfile.mkdtemp()) / "x.age"
    whole = asyncio.run(encrypted(recipient))
    path.write_bytes(whole)
    if decrypted(path, identity) != PLAIN or PLAIN[:100] in whole:
        sys.exit("FAIL: age_image_check: round trip")
    sys.stdout.write("PASS: age_image_check: round trip\n")
    refused("another key", lambda: decrypted(path, other))
    refused("no key", lambda: decrypted(path, b""))
    refused("a bad recipient", lambda: asyncio.run(encrypted("age1" + "q" * 58)))
    path.write_bytes(whole[:-1])
    refused("a cut file", lambda: decrypted(path, identity))
    path.write_bytes(asyncio.run(encrypted(recipient, fail=True)))
    refused("an export whose source broke", lambda: decrypted(path, identity))


if __name__ == "__main__":
    main()
