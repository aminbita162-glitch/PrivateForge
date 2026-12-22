from __future__ import annotations

import asyncio
import io
import uuid

import pytest
from starlette.types import Message, Receive, Scope, Send

from app.core.clock import SystemClock
from app.core.middleware import RequestContextMiddleware
from app.core.request_id import new_request_id, parse_request_id
from tests.conftest import log_records
from tests.http_client import AppClient

VALID_V7 = "0190f3a4-7b2c-7d3e-8f40-123456789abc"


def test_new_request_id_is_canonical_uuid7() -> None:
    value = new_request_id()
    assert uuid.UUID(value).version == 7
    assert parse_request_id(value) == value


def test_response_carries_generated_request_id(client: AppClient) -> None:
    response = client.get("/api/v1/health")
    assert parse_request_id(response.headers["x-request-id"]) is not None


def test_valid_incoming_request_id_is_propagated(client: AppClient) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": VALID_V7.upper()})
    assert response.headers["x-request-id"] == VALID_V7


@pytest.mark.parametrize(
    "raw",
    [
        str(uuid.UUID(int=0x1234, version=4)),
        "not-a-uuid",
        "PFCANARY-injected-value-0000000000000",
        VALID_V7 + "0",
        "{" + VALID_V7[1:-1] + "}",
        VALID_V7.replace("-", ""),
    ],
)
def test_invalid_incoming_request_id_is_replaced(
    client: AppClient, log_stream: io.StringIO, raw: str
) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": raw})
    returned = response.headers["x-request-id"]
    assert returned != raw
    assert parse_request_id(returned) == returned
    assert raw not in log_stream.getvalue()


def test_duplicate_request_id_headers_are_replaced(client: AppClient) -> None:
    other = "0190f3a4-7b2c-7d3e-8f40-cba987654321"
    response = client.get(
        "/api/v1/health", headers=[("X-Request-ID", VALID_V7), ("X-Request-ID", other)]
    )
    assert response.headers["x-request-id"] not in {VALID_V7, other}


def test_non_ascii_request_id_is_replaced(client: AppClient) -> None:
    response = client.get("/api/v1/health", headers=[(b"X-Request-ID", "\u00e9".encode("latin-1"))])
    assert parse_request_id(response.headers["x-request-id"]) is not None


def test_request_log_contains_metadata_only(
    unlocked_client: AppClient, log_stream: io.StringIO
) -> None:
    unlocked_client.get("/api/v1/health?q=PFCANARYquery", headers={"Cookie": "a=PFCANARYcookie"})
    unlocked_client.get("/api/v1/PFCANARYpath")
    records = [r for r in log_records(log_stream) if r["event"] == "request.completed"]
    assert [r["route"] for r in records] == ["/api/v1/health", "<unmatched>"]
    assert [r["status"] for r in records] == [200, 404]
    for record in records:
        assert set(record) == {
            "event",
            "level",
            "ts",
            "method",
            "route",
            "status",
            "duration_ms",
            "request_id",
        }
    assert "PFCANARY" not in log_stream.getvalue()


def test_non_http_scopes_pass_through_untouched() -> None:
    seen: list[Scope] = []

    async def inner(scope: Scope, _receive: Receive, _send: Send) -> None:
        seen.append(scope)

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(_message: Message) -> None:
        return None

    middleware = RequestContextMiddleware(inner, clock=SystemClock())
    scope: Scope = {"type": "lifespan"}
    asyncio.run(middleware(scope, receive, send))
    assert seen == [{"type": "lifespan"}]
