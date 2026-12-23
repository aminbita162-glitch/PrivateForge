"""Malware verdict on the uploaded bytes (C8 step 1).

CORE has no virus scanner: a file is compared with a list of blocked SHA-256 values and then
has to pass the type, size, bomb and re-encoding checks. With a ClamAV socket (FULL) the bytes
are also streamed to the daemon. A scanner that does not answer is an error, never a pass.
"""

from __future__ import annotations

import hashlib
import socket
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

ENGINE_SANDBOX: Final = "sandbox-only"
ENGINE_CLAMAV: Final = "clamav"
_CHUNK: Final = 64 * 1024
_TIMEOUT_S: Final = 60.0
_MAX_REPLY: Final = 4096


class ScanError(Exception):
    """No verdict: the file stays blocked."""


class Scanner(Protocol):
    @property
    def engine(self) -> str: ...

    def infected(self, content: bytes) -> bool:
        """True for a file that must be destroyed; ScanError without a verdict."""
        ...


def read_blocklist(path: Path | None) -> frozenset[str]:
    """Hex SHA-256 values, one per line; "#" starts a comment."""
    if path is None:
        return frozenset()
    lines = path.read_text(encoding="ascii").splitlines()
    return frozenset(value for line in lines if (value := line.partition("#")[0].strip().lower()))


@dataclass(frozen=True)
class BlocklistScanner:
    blocked: frozenset[str] = frozenset()
    engine: str = ENGINE_SANDBOX

    def infected(self, content: bytes) -> bool:
        return hashlib.sha256(content).hexdigest() in self.blocked


@dataclass(frozen=True)
class ClamScanner:
    """INSTREAM over the unix socket of clamd, behind the blocklist."""

    socket_path: Path
    blocklist: BlocklistScanner
    engine: str = ENGINE_CLAMAV

    def infected(self, content: bytes) -> bool:
        if self.blocklist.infected(content):
            return True
        try:
            reply = self._ask(content)
        except OSError:
            raise ScanError from None
        if reply == b"stream: OK":
            return False
        if reply.startswith(b"stream: ") and reply.endswith(b" FOUND"):
            return True
        raise ScanError

    def _ask(self, content: bytes) -> bytes:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(_TIMEOUT_S)
            client.connect(str(self.socket_path))
            client.sendall(b"zINSTREAM\0")
            for start in range(0, len(content), _CHUNK):
                piece = content[start : start + _CHUNK]
                client.sendall(struct.pack(">I", len(piece)) + piece)
            client.sendall(struct.pack(">I", 0))
            reply = b""
            while len(reply) < _MAX_REPLY and (piece := client.recv(_MAX_REPLY)):
                reply += piece
        return reply.strip(b"\0\n ")


def build_scanner(clamd_socket: Path | None, blocked_hashes: Path | None) -> Scanner:
    blocklist = BlocklistScanner(read_blocklist(blocked_hashes))
    return blocklist if clamd_socket is None else ClamScanner(clamd_socket, blocklist)
