from __future__ import annotations

from tests.http_client import AppClient


def test_health_returns_only_status_ok(client: AppClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_exposes_no_server_internals(client: AppClient) -> None:
    response = client.get("/api/v1/health")
    assert "server" not in response.headers
    assert "x-powered-by" not in response.headers


def test_interactive_docs_and_openapi_are_not_served(client: AppClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json", "/api/v1/openapi.json"):
        assert client.get(path).status_code == 404
