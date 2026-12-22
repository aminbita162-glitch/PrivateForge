"""OpenAPI generation gate (ADD-17): the schema must be generatable.

Regression test: `EventStream` routes used to crash `get_openapi` with an
`UnboundLocalError`, because the response class had no `status_code` default.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.main import create_app


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    return create_app().openapi()


def test_schema_generates(schema: dict[str, Any]) -> None:
    assert schema["openapi"].startswith("3.")
    paths: dict[str, Any] = schema["paths"]
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/models" in paths


def test_stream_routes_have_a_status_code(schema: dict[str, Any]) -> None:
    """SSE routes must describe a response code, not crash generation."""
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method in {"get", "post", "patch", "delete", "put"}:
                assert operation["responses"], (path, method)


def test_c5_route_table_is_complete(schema: dict[str, Any]) -> None:
    """Every C5 endpoint appears in the schema."""
    expected = {
        ("post", "/api/v1/auth/login"),
        ("post", "/api/v1/auth/login/totp"),
        ("post", "/api/v1/auth/recovery/use"),
        ("post", "/api/v1/auth/logout"),
        ("post", "/api/v1/auth/reauth"),
        ("get", "/api/v1/auth/me"),
        ("post", "/api/v1/auth/totp/enroll"),
        ("post", "/api/v1/auth/totp/verify"),
        ("post", "/api/v1/auth/password/change"),
        ("get", "/api/v1/auth/sessions"),
        ("delete", "/api/v1/auth/sessions/{session_id}"),
        ("get", "/api/v1/models"),
        ("post", "/api/v1/conversations"),
        ("get", "/api/v1/conversations"),
        ("get", "/api/v1/conversations/{conversation_id}"),
        ("patch", "/api/v1/conversations/{conversation_id}"),
        ("delete", "/api/v1/conversations/{conversation_id}"),
        ("get", "/api/v1/conversations/{conversation_id}/tree"),
        ("get", "/api/v1/search"),
        ("post", "/api/v1/conversations/{conversation_id}/messages"),
        ("post", "/api/v1/messages/{message_id}/cancel"),
        ("post", "/api/v1/messages/{message_id}/resume"),
        ("get", "/api/v1/usage"),
        ("get", "/api/v1/admin/health"),
    }
    present = {
        (method, path)
        for path, item in schema["paths"].items()
        for method in ("get", "post", "patch", "delete", "put")
        if method in item
    }
    assert expected <= present
