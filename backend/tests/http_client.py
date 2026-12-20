"""Synchronous test client over httpx.ASGITransport (no network, no server)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence

import httpx
from fastapi import FastAPI

Headers = Mapping[str, str] | Sequence[tuple[str, str]] | Sequence[tuple[bytes, bytes]]


class AppClient:
    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Headers | None = None,
        json: object = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        return asyncio.run(self._request(method, url, headers, json, content))

    async def _request(
        self,
        method: str,
        url: str,
        headers: Headers | None,
        json: object,
        content: bytes | None,
    ) -> httpx.Response:
        transport = httpx.ASGITransport(app=self._app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, url, headers=headers, json=json, content=content)

    def get(self, url: str, *, headers: Headers | None = None) -> httpx.Response:
        return self.request("GET", url, headers=headers)

    def post(
        self,
        url: str,
        *,
        headers: Headers | None = None,
        json: object = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        return self.request("POST", url, headers=headers, json=json, content=content)
