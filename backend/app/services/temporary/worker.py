"""Files of temporary chats travel to the worker over a socket, not through the database (D7).

The sandbox and the text recognition exist in the worker only. One request per connection: a
JSON line {"name", "mime", "size"} and the bytes; the answer is a JSON line {"report", "image"}
with two sizes, then the report and the sanitized picture. The socket is on the tmpfs that the
backend and the worker share for questions; the worker keeps nothing.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol

from app.services.files.store import PARSE_ERROR, SCAN_ERROR

#: Waiting for other files included; a long scanned document takes several minutes.
TIMEOUT_S: Final = 900.0


@dataclass(frozen=True)
class Processed:
    """What the worker found out about one file; every text is masked already (class S)."""

    scan_status: str = SCAN_ERROR
    parse_status: str = PARSE_ERROR
    engine: str = "sandbox-only"
    ocr_text: str | None = field(default=None, repr=False)
    chunks: list[tuple[str, dict[str, object]]] = field(default_factory=list, repr=False)
    #: What was blacked out in the sanitized picture, by kind.
    hidden: dict[str, int] = field(default_factory=dict)
    image: bytes = field(default=b"", repr=False)

    def dump(self) -> bytes:
        report = {name: getattr(self, name) for name in self.__dataclass_fields__}
        del report["image"]
        raw = json.dumps(report).encode()
        sizes = json.dumps({"report": len(raw), "image": len(self.image)}).encode()
        return sizes + b"\n" + raw + self.image

    @classmethod
    def load(cls, report: bytes, image: bytes) -> Processed:
        values: dict[str, Any] = json.loads(report)
        values["chunks"] = [(str(text), dict(meta)) for text, meta in values["chunks"]]
        return cls(**values, image=image)


class FileWorker(Protocol):
    async def process(self, name: str, mime: str, content: bytes) -> Processed:
        """OSError, EOFError, TimeoutError or ValueError when there is no answer."""
        ...


class SocketFileWorker:
    def __init__(self, path: Path, timeout_s: float = TIMEOUT_S) -> None:
        self._path = path
        self._timeout_s = timeout_s

    async def process(self, name: str, mime: str, content: bytes) -> Processed:
        async with asyncio.timeout(self._timeout_s):
            reader, writer = await asyncio.open_unix_connection(self._path)
            try:
                head = {"name": name, "mime": mime, "size": len(content)}
                writer.write(json.dumps(head).encode() + b"\n" + content)
                await writer.drain()
                sizes = json.loads(await reader.readline())
                report = await reader.readexactly(int(sizes["report"]))
                return Processed.load(report, await reader.readexactly(int(sizes["image"])))
            finally:
                writer.close()
