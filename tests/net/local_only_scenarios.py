"""Scenarios of the LOCAL_ONLY capture (Phase 11 D5, D6, images Phase 12), sent over HTTP.

Fed to the backend container by tests/net/local_only_capture.sh:
    python - local    20 LOCAL_ONLY scenarios; every answer must come from the local model
    python - absent   the local model is gone: a clear error and nothing else (CH-5)
    python - control  one SENSITIVE message that must reach the external provider mock
    python - session  only print the request headers of a new session (tests/chaos)
All data is synthetic (R-069).
"""

from __future__ import annotations

import asyncio
import io
import json
import secrets
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from http.client import HTTPConnection
from typing import Any, Final

from PIL import Image, ImageDraw, ImageFont

from app.api.cookies import CSRF_COOKIE, SESSION_COOKIE
from app.api.deps import CSRF_HEADER
from app.core.config import Settings
from app.db.uuid7 import new_id
from app.main import create_app
from app.services.auth.service import AuthService
from app.services.auth.store import UserRecord
from app.services.auth.tokens import csrf_token

HOST: Final = "127.0.0.1:8000"
USER_AGENT: Final = "local-only-capture"
LOCAL_ANSWER: Final = "Local stub answer"
MOCK_ANSWER: Final = "Hello from the mock"
WANTED: Final = 20
TITLE_WAIT_S: Final = 30.0
TIMEOUT_S: Final = 120.0
#: The worker looks for keys every 5 s and for jobs every 5 s; OCR has a limit of 60 s.
FILE_WAIT_S: Final = 120.0


class ScenarioError(Exception):
    """A scenario did not behave as required."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise ScenarioError(message)


async def browser_headers() -> dict[str, str]:
    """A synthetic owner with a session, as after a login."""
    app = create_app(settings=Settings(), log_stream=io.StringIO())
    auth = app.state.auth
    if not isinstance(auth, AuthService):
        msg = "no auth service"
        raise ScenarioError(msg)
    user_id = new_id()
    user = UserRecord(
        id=user_id,
        email=f"u{user_id.hex}@test.invalid",
        password_hash=secrets.token_hex(16),
        must_change_password=False,
        totp_secret_enc=None,
        totp_enabled=True,
        totp_last_step=0,
        role="owner",
        is_active=True,
    )
    client = auth.fingerprints.client("127.0.0.1", USER_AGENT)
    async with auth.sessions._store.begin() as tx:
        await tx.insert_user(user)
    async with auth.sessions._store.begin() as tx:
        principal = await auth.sessions.create(tx, user, client)
    await app.state.db_engine.dispose()
    csrf = csrf_token(principal.session.csrf_seed, principal.session.id)
    return {
        "Host": HOST,
        "Origin": f"https://{HOST}",
        "User-Agent": USER_AGENT,
        "Cookie": f"{SESSION_COOKIE}={principal.new_token}; {CSRF_COOKIE}={csrf}",
        CSRF_HEADER: csrf,
        "Content-Type": "application/json",
    }


@dataclass(frozen=True)
class Reply:
    """The events of one answer."""

    events: list[tuple[str, dict[str, Any]]]

    @property
    def text(self) -> str:
        return "".join(data["delta"] for name, data in self.events if name == "token")

    @property
    def status(self) -> str:
        name, data = self.events[-1]
        return str(data["status"]) if name == "message.end" else "no end"

    @property
    def error(self) -> str | None:
        codes = [str(data["code"]) for name, data in self.events if name == "error"]
        return codes[0] if codes else None


def parse(raw: bytes) -> Reply:
    events: list[tuple[str, dict[str, Any]]] = []
    for frame in raw.decode("utf-8").split("\n\n"):
        rows = [line.split(": ", 1) for line in frame.split("\n") if line and line[0] != ":"]
        fields = {row[0]: row[1] for row in rows if len(row) > 1}
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    require(events, "no events")
    return Reply(events)


class Api:
    def __init__(self, headers: dict[str, str]) -> None:
        self._headers = headers

    def raw(self, method: str, path: str, body: object = None, **headers: str) -> tuple[int, bytes]:
        """One request; waits when the rate limit asks for it."""
        data = None if body is None else json.dumps(body).encode("utf-8")
        extra = {name.replace("_", "-"): value for name, value in headers.items()}
        while True:
            connection = HTTPConnection(HOST, timeout=TIMEOUT_S)
            try:
                connection.request(method, f"/api/v1{path}", data, {**self._headers, **extra})
                response = connection.getresponse()
                content = response.read()
                wait = response.getheader("Retry-After")
            finally:
                connection.close()
            if response.status != HTTPStatus.TOO_MANY_REQUESTS or wait is None:
                return response.status, content
            time.sleep(int(wait))

    def call(self, method: str, path: str, body: object = None, **headers: str) -> dict[str, Any]:
        status, content = self.raw(method, path, body, **headers)
        require(status < HTTPStatus.BAD_REQUEST, f"{method} {path.split('/')[1]} => {status}")
        value = json.loads(content)
        require(isinstance(value, dict), "not an object")
        return dict(value)

    def conversation(self, sensitivity: str = "LOCAL_ONLY", **fields: object) -> str:
        body = {"title": "synthetic", "sensitivity": sensitivity, **fields}
        return str(self.call("POST", "/conversations", body)["id"])

    def send(self, conversation: str, content: str, key: str = "", **fields: object) -> Reply:
        status, raw = self.raw(
            "POST",
            f"/conversations/{conversation}/messages",
            {"content": content, **fields},
            Idempotency_Key=key or uuid.uuid4().hex,
        )
        require(status == HTTPStatus.OK, f"message => {status}")
        return parse(raw)

    def ask(self, conversation: str, content: str, key: str = "", **fields: object) -> str:
        """Send and require a complete answer of the local model."""
        reply = self.send(conversation, content, key, **fields)
        require(reply.status == "COMPLETED", f"status {reply.status}, error {reply.error}")
        require(reply.text.startswith(LOCAL_ANSWER), "the answer is not from the local model")
        return reply.text

    def upload(self, conversation: str, name: str, content: bytes) -> str:
        """Upload a file and wait until the worker has finished with it."""
        boundary = uuid.uuid4().hex
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="conversation_id"\r\n\r\n'
            f"{conversation}\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="upload"; filename="{name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        )
        data = head.encode() + content + f"\r\n--{boundary}--\r\n".encode()
        kind = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        connection = HTTPConnection(HOST, timeout=TIMEOUT_S)
        try:
            connection.request("POST", "/api/v1/files", data, {**self._headers, **kind})
            response = connection.getresponse()
            reply = json.loads(response.read())
        finally:
            connection.close()
        require(response.status == HTTPStatus.CREATED, f"upload => {response.status}")
        file_id = str(reply["file"]["id"])
        deadline = time.monotonic() + FILE_WAIT_S
        state = "PENDING"
        while state == "PENDING" and time.monotonic() < deadline:
            time.sleep(1)
            state = str(self.call("GET", f"/files/{file_id}")["file"]["parse_status"])
        require(state == "COMPLETED", f"file is {state}")
        return file_id

    def leaf(self, conversation: str) -> str:
        return str(self.call("GET", f"/conversations/{conversation}/tree")["active_leaf_id"])

    def external_sends(self) -> int:
        """Rows of egress_audit, allowed and denied."""
        return int(self.call("GET", "/admin/egress-audit")["checked"])


def local_calls() -> int:
    """Chat requests the local model stub has accepted."""
    connection = HTTPConnection("ollama", 11434, timeout=TIMEOUT_S)
    try:
        connection.request("GET", "/stub/chat-count")
        return int(json.loads(connection.getresponse().read())["count"])
    finally:
        connection.close()


# -- scenarios -----------------------------------------------------------------------


def short_text(api: Api) -> None:
    api.ask(api.conversation(), "What is a hash table?")


def follow_up(api: Api) -> None:
    where = api.conversation()
    require(api.ask(where, "First question") != api.ask(where, "Second question"), "same context")


def long_text(api: Api) -> None:
    api.ask(api.conversation(), "word " * 3600)


def repeated_question(api: Api) -> None:
    where = api.conversation()
    for _ in range(2):
        api.ask(where, "The same question again")


def repeated_request(api: Api) -> None:
    where, key, before = api.conversation(), uuid.uuid4().hex, local_calls()
    require(api.ask(where, "Once", key) == api.ask(where, "Once", key), "answers differ")
    require(local_calls() == before + 1, "a repeated request was sent twice")


def title_generation(api: Api) -> None:
    where = api.conversation(title=None)
    api.ask(where, "Please name this conversation")
    deadline = time.monotonic() + TITLE_WAIT_S
    while time.monotonic() < deadline:
        title = api.call("GET", f"/conversations/{where}")["title"]
        if title is not None:
            require(str(title).startswith(LOCAL_ANSWER), "the title is not from the local model")
            return
        time.sleep(0.2)
    require(condition=False, message="no title")


def summarization(api: Api) -> None:
    """Four questions of which only two fit: the older turns are summarized."""
    where = api.conversation()
    for number in range(3):
        api.ask(where, f"{number} " + "history " * 1125)
    before = local_calls()
    api.ask(where, "3 " + "history " * 1125)
    require(local_calls() == before + 2, "no summary was made")


def large_history(api: Api) -> None:
    where = api.conversation()
    for number in range(6):
        api.ask(where, f"Short turn {number}")


def context_question(api: Api) -> None:
    api.ask(api.conversation(), "Context: the backup runs at 02:00.\n\nWhen does it run?")


def regenerate(api: Api) -> None:
    where = api.conversation()
    api.ask(where, "Try this twice")
    api.ask(where, "", regenerate=True)


def edit_first_message(api: Api) -> None:
    where = api.conversation()
    api.ask(where, "Original")
    api.ask(where, "Edited", parent_id=None)


def branch(api: Api) -> None:
    where = api.conversation()
    api.ask(where, "Root")
    parent = api.leaf(where)
    api.ask(where, "Main line")
    api.ask(where, "Other line", parent_id=parent)


def screenshot() -> bytes:
    """A readable picture made on the spot."""
    image = Image.new("RGB", (720, 160), (255, 255, 255))
    pen = ImageDraw.Draw(image)
    pen.text((24, 24), "The meeting starts at ten", (0, 0, 0), font=ImageFont.load_default(36))
    pen.text((24, 88), "Bring the printed report", (0, 0, 0), font=ImageFont.load_default(36))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def image_text(api: Api) -> None:
    """OCR in the worker; only the recognized text goes to the local model."""
    where = api.conversation()
    file_id = api.upload(where, "screen.png", screenshot())
    api.ask(where, "What does it say?", attachments=[file_id])
    leaf = api.leaf(where)
    preview = api.call("GET", f"/messages/{leaf}/egress-preview")
    require(preview["external"] is False and preview["turns"] == [], "the preview is external")


def image_original(api: Api) -> None:
    """The local model sees the original; the sanitized way out is refused."""
    where = api.conversation()
    file_id = api.upload(where, "screen.png", screenshot())
    api.ask(where, "Describe it", attachments=[file_id], image_mode="local_vlm")
    status, _ = api.raw(
        "POST",
        f"/conversations/{where}/messages",
        {"content": "send it", "attachments": [file_id], "image_mode": "sanitized"},
        Idempotency_Key=uuid.uuid4().hex,
    )
    require(status == HTTPStatus.CONFLICT, f"sanitized image in LOCAL_ONLY => {status}")


def persian_text(api: Api) -> None:
    api.ask(api.conversation(), "سلام، لطفا این متن را کوتاه کن.")


def source_code(api: Api) -> None:
    api.ask(api.conversation(), "Review:\n```python\nprint('https://example.com/api')\n```")


def personal_data(api: Api) -> None:
    secret = "sk-" + secrets.token_hex(24)
    api.ask(api.conversation(), f"Mail sara@example.org, phone +49 30 1234567, key {secret}")


def external_profile_selected(api: Api) -> None:
    models = api.call("GET", "/models")["models"]
    fast = next(item["id"] for item in models if item["display_name"] == "Fast")
    api.ask(api.conversation(model_profile_id=fast), "Selected: the external profile")


def preview_and_replay(api: Api) -> None:
    where = api.conversation()
    text = api.ask(where, "Show what leaves")
    leaf = api.leaf(where)
    preview = api.call("GET", f"/messages/{leaf}/egress-preview")
    require(preview["external"] is False and preview["turns"] == [], "the preview is external")
    status, raw = api.raw("POST", f"/messages/{leaf}/resume")
    require(status == HTTPStatus.OK and parse(raw).text == text, "the replay differs")


def raised_sensitivity(api: Api) -> None:
    where = api.conversation("PUBLIC")
    api.call("PATCH", f"/conversations/{where}", {"sensitivity": "LOCAL_ONLY"})
    api.ask(where, "Raised before the first message")


SCENARIOS: Final[tuple[Callable[[Api], None], ...]] = (
    short_text,
    follow_up,
    long_text,
    repeated_question,
    repeated_request,
    title_generation,
    summarization,
    large_history,
    context_question,
    regenerate,
    edit_first_message,
    branch,
    image_text,
    image_original,
    persian_text,
    source_code,
    personal_data,
    external_profile_selected,
    preview_and_replay,
    raised_sensitivity,
)


# -- modes ---------------------------------------------------------------------------


def say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def run_local(api: Api) -> None:
    require(len(SCENARIOS) == WANTED, "wrong number of scenarios")
    for number, scenario in enumerate(SCENARIOS, start=1):
        try:
            scenario(api)
        except ScenarioError as exc:
            msg = f"{scenario.__name__}: {exc}"
            raise ScenarioError(msg) from None
        say(f"PASS scenario {number:2d} {scenario.__name__}")
    require(api.external_sends() == 0, "egress_audit has rows")


def run_absent(api: Api) -> None:
    before = api.external_sends()
    reply = api.send(api.conversation(), "Is anybody there?")
    require(reply.status == "FAILED", f"status {reply.status}")
    require(reply.error == "PROVIDER_UNAVAILABLE", f"error {reply.error}")
    require(reply.text == "", "text without a model")
    require(api.external_sends() == before, "egress_audit has new rows")
    say("PASS CH-5: PROVIDER_UNAVAILABLE, no external send recorded")


def run_control(api: Api) -> None:
    before = api.external_sends()
    reply = api.send(api.conversation("SENSITIVE"), "This one may leave")
    require(reply.status == "COMPLETED", f"status {reply.status}, error {reply.error}")
    require(reply.text == MOCK_ANSWER, "the answer is not from the external mock")
    require(api.external_sends() == before + 1, "egress_audit has no new row")
    say("PASS control: the SENSITIVE message reached the external mock")


MODES: Final[dict[str, Callable[[Api], None]]] = {
    "local": run_local,
    "absent": run_absent,
    "control": run_control,
}


def main() -> int:
    if sys.argv[1] == "session":
        say(json.dumps(asyncio.run(browser_headers())))
        return 0
    try:
        MODES[sys.argv[1]](Api(asyncio.run(browser_headers())))
    except ScenarioError as exc:
        say(f"FAIL {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
