from __future__ import annotations

import io
import json
import string
from typing import Literal

from fastapi import FastAPI
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import code_for_status, sanitize_validation_errors
from tests.conftest import log_records
from tests.http_client import AppClient

CANARY_PREFIX = "PFCANARY"
canaries = st.text(alphabet=string.ascii_letters + string.digits, min_size=12, max_size=40).map(
    lambda suffix: CANARY_PREFIX + suffix
)


class Inner(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: int
    mode: Literal["a", "b"]
    code: str = Field(pattern=r"^[0-9]{4}$", max_length=4)
    inner: Inner


def _mount_probe_routes(app: FastAPI) -> None:
    @app.post("/probe")
    async def probe(payload: Payload) -> dict[str, str]:
        return {"mode": payload.mode}

    @app.get("/boom")
    async def boom() -> dict[str, str]:
        msg = f"{CANARY_PREFIX}internal-detail"
        raise RuntimeError(msg)


def _assert_envelope(body: dict[str, object], code: str) -> dict[str, object]:
    assert set(body) == {"error"}
    error = body["error"]
    assert isinstance(error, dict)
    assert error["code"] == code
    assert isinstance(error["message"], str)
    assert isinstance(error["request_id"], str)
    return error


def test_unknown_route_uses_error_envelope(unlocked_client: AppClient) -> None:
    response = unlocked_client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    error = _assert_envelope(response.json(), "NOT_FOUND")
    assert error["request_id"] == response.headers["x-request-id"]


def test_wrong_method_uses_error_envelope(client: AppClient) -> None:
    response = client.post("/api/v1/health")
    assert response.status_code == 405
    _assert_envelope(response.json(), "METHOD_NOT_ALLOWED")
    assert response.headers["allow"] == "GET"


def test_unhandled_error_hides_details(app: FastAPI, log_stream: io.StringIO) -> None:
    _mount_probe_routes(app)
    response = AppClient(app).get("/boom")
    assert response.status_code == 500
    _assert_envelope(response.json(), "INTERNAL_ERROR")
    assert CANARY_PREFIX not in response.text
    assert CANARY_PREFIX not in log_stream.getvalue()
    events = [r["event"] for r in log_records(log_stream)]
    assert "request.unhandled_error" in events


def test_malformed_json_is_a_validation_error(app: FastAPI) -> None:
    _mount_probe_routes(app)
    response = AppClient(app).post(
        "/probe", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 422
    _assert_envelope(response.json(), "VALIDATION_ERROR")


@given(canary=canaries)
def test_validation_errors_never_echo_submitted_values(
    app: FastAPI, log_stream: io.StringIO, canary: str
) -> None:
    _mount_probe_routes(app)
    bad_bodies: list[dict[str, object]] = [
        {"number": canary, "mode": "a", "code": "1234", "inner": {"count": 1}},
        {"number": 1, "mode": canary, "code": "1234", "inner": {"count": 1}},
        {"number": 1, "mode": "a", "code": canary, "inner": {"count": 1}},
        {"number": 1, "mode": "a", "code": "1234", "inner": {"count": canary}},
        {"number": 1, "mode": "a", "code": "1234", "inner": {"count": 1}, canary: 1},
        {"number": 1, "mode": "a", "code": "1234", "inner": {"count": 1, canary: canary}},
    ]
    client = AppClient(app)
    for body in bad_bodies:
        response = client.post("/probe", json=body)
        assert response.status_code == 422
        error = _assert_envelope(response.json(), "VALIDATION_ERROR")
        assert canary not in response.text
        assert canary not in json.dumps(dict(response.headers))
        details = error["details"]
        assert isinstance(details, list)
        assert details
        for item in details:
            assert set(item) == {"loc", "type"}
    assert canary not in log_stream.getvalue()


def test_sanitize_masks_unsafe_location_parts() -> None:
    errors = [
        {"type": "extra_forbidden", "loc": ("body", "safe_looking_key"), "input": 1},
        {"type": "int_parsing", "loc": ("body", "items", 3, "with space"), "input": "x"},
        {"type": "missing", "loc": ("body", "number"), "ctx": {"a": 1}},
    ]
    assert sanitize_validation_errors(errors) == [
        {"loc": ["body", "*"], "type": "extra_forbidden"},
        {"loc": ["body", "items", 3, "*"], "type": "int_parsing"},
        {"loc": ["body", "number"], "type": "missing"},
    ]


def test_sanitize_ignores_malformed_error_lists() -> None:
    assert sanitize_validation_errors("not a list") == []
    assert sanitize_validation_errors([1, {"loc": "body"}]) == [{"loc": [], "type": "invalid"}]


def test_status_code_mapping() -> None:
    assert code_for_status(423) == "LOCKED"
    assert code_for_status(429) == "RATE_LIMITED"
    assert code_for_status(418) == "HTTP_418"
