"""HTTP client of the chaos suite (standard library only), one request per call.

Runs in a container of its own on net_web, so it outlives the backend that the suite kills. The
headers of the session come from the file /session. Every command prints one JSON object:

    python client.py conversation <SENSITIVITY>
    python client.py send <conversation> <text> [<file id>]
    python client.py tree <conversation>
    python client.py upload <conversation> <text|picture>
    python client.py get <path>
"""

from __future__ import annotations

import json
import struct
import sys
import time
import uuid
import zlib
from collections.abc import Callable
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any, Final

BACKEND: Final = ("backend", 8000)
TIMEOUT_S: Final = 90.0
SESSION: Final = Path("/session")
#: Large enough that a full volume cannot take it, small enough for an upload.
TEXT_BYTES: Final = 200_000
#: Several seconds of text recognition on one CPU, and far from its limit of 60 s.
PICTURE_SIZE: Final = (640, 480)

Answer = dict[str, Any]


def request(method: str, path: str, body: bytes | None = None, **headers: str) -> Answer:
    """One request; a connection that breaks is an answer as well."""
    own = json.loads(SESSION.read_text(encoding="utf-8"))
    own |= {name.replace("_", "-"): value for name, value in headers.items()}
    started = time.monotonic()
    connection = HTTPConnection(*BACKEND, timeout=TIMEOUT_S)
    raw, status = b"", 0
    try:
        connection.request(method, f"/api/v1{path}", body, own)
        response = connection.getresponse()
        status = response.status
        while piece := response.read1(65536):
            raw += piece
    except (OSError, HTTPException) as exc:
        return {"http": status, "broken": type(exc).__name__, "raw": raw.decode("utf-8", "replace")}
    finally:
        connection.close()
    seconds = round(time.monotonic() - started, 2)
    return {"http": status, "seconds": seconds, "raw": raw.decode("utf-8")}


def parsed(answer: Answer) -> Answer:
    """The JSON body beside the status; of an error only its code."""
    raw = answer.pop("raw")
    if answer["http"] == 0 or "broken" in answer:
        return answer
    body = json.loads(raw) if raw else {}
    if "error" in body:
        return {**answer, "code": body["error"]["code"]}
    return {**answer, "body": body}


def events(raw: str) -> list[tuple[str, Answer]]:
    found: list[tuple[str, Answer]] = []
    for frame in raw.split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in frame.split("\n") if ": " in line and line[0] != ":"
        )
        if "event" in fields and "data" in fields:
            found.append((fields["event"], json.loads(fields["data"])))
    return found


def conversation(sensitivity: str) -> Answer:
    body = json.dumps({"title": "synthetic", "sensitivity": sensitivity}).encode()
    return parsed(request("POST", "/conversations", body))


def send(where: str, text: str, file_id: str = "") -> Answer:
    asked = {"content": text, **({"attachments": [file_id]} if file_id else {})}
    answer = request(
        "POST",
        f"/conversations/{where}/messages",
        json.dumps(asked).encode(),
        Idempotency_Key=uuid.uuid4().hex,
    )
    if answer["http"] != 200:
        return parsed(answer)
    found = events(answer.pop("raw"))
    end = [data for name, data in found if name == "message.end"]
    errors = [data["code"] for name, data in found if name == "error"]
    return {
        **answer,
        "status": end[0]["status"] if end else None,
        "error": errors[0] if errors else None,
        "text": "".join(data["delta"] for name, data in found if name == "token"),
    }


def tree(where: str) -> Answer:
    answer = parsed(request("GET", f"/conversations/{where}/tree"))
    if "body" in answer:
        rows = answer.pop("body")["messages"]
        answer["messages"] = [{"role": r["role"], "status": r["status"]} for r in rows]
    return answer


def picture() -> bytes:
    """A PNG with noise-free stripes: enough pixels to keep the recognizers busy for a while."""
    width, height = PICTURE_SIZE
    row = b"\0" + b"".join(b"\0\0\0" if (x // 9) % 2 else b"\xff\xff\xff" for x in range(width))
    blank = b"\0" + b"\xff" * (3 * width)
    rows = b"".join(row if (y // 11) % 3 == 0 else blank for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def upload(where: str, kind: str) -> Answer:
    content = (
        picture()
        if kind == "picture"
        else (b"A synthetic line of text.\n" * TEXT_BYTES)[:TEXT_BYTES]
    )
    name = "screen.png" if kind == "picture" else "notes.txt"
    boundary = uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="conversation_id"\r\n\r\n{where}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="upload"; filename="{name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    )
    body = head.encode() + content + f"\r\n--{boundary}--\r\n".encode()
    kind_header = f"multipart/form-data; boundary={boundary}"
    return parsed(request("POST", "/files", body, Content_Type=kind_header))


def get(path: str) -> Answer:
    return parsed(request("GET", path))


COMMANDS: Final[dict[str, Callable[..., Answer]]] = {
    "conversation": conversation,
    "send": send,
    "tree": tree,
    "upload": upload,
    "get": get,
}


if __name__ == "__main__":
    sys.stdout.write(json.dumps(COMMANDS[sys.argv[1]](*sys.argv[2:])) + "\n")
