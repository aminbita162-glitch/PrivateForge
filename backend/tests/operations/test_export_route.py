"""POST /admin/export: two confirmations, one download."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.services.export.age import AgeError
from app.services.export.archive import parse_bytes
from app.services.export.service import Exporter
from app.services.operations.model import Kind
from tests.auth.conftest import error_code
from tests.export.desk import Desk, PlainCipher, fill, new_desk
from tests.operations.conftest import Office
from tests.operations.test_dual_control import RECIPIENT

PARAMS: dict[str, object] = {"recipient": RECIPIENT}


@pytest.fixture
async def data(office: Office, tmp_path: Path) -> Desk:
    made = await new_desk(office.world.clock, tmp_path / "export")
    made.user = office.world.user().id
    await fill(made)
    office.site.app.state.exporter = made.exporter
    return made


async def test_the_download_is_the_archive(office: Office, data: Desk) -> None:
    browser = office.site.browser
    operation = await office.cooled(Kind.FULL_EXPORT, PARAMS)
    body = {"operation_id": operation, "recipient": RECIPIENT}
    assert error_code(await browser.post("/admin/export", body)) == "REAUTH_REQUIRED"
    await office.site.reauth("export")
    # The signature is missing: only requested so far.
    assert error_code(await browser.post("/admin/export", body)) == "OPERATION_STATE"
    assert (await office.execute(operation, PARAMS)).json() == {"state": "AUTHORIZED"}
    await office.site.reauth("export")
    reply = await browser.post("/admin/export", body)
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "application/octet-stream"
    assert reply.headers["cache-control"] == "no-store"
    assert "privateforge-export.tar.age" in reply.headers["content-disposition"]
    assert len(parse_bytes(reply.content)) > 5
    [event] = data.audit.events
    assert (event.action.value, event.actor) == ("content.exported", data.user)
    await office.site.reauth("export")
    assert error_code(await browser.post("/admin/export", body)) == "OPERATION_STATE"


class NoAge(PlainCipher):
    async def encrypt(self, recipient: str, chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        async for _ in chunks:
            raise AgeError("age cannot be started")
        yield b""


async def test_a_failure_before_the_first_byte_is_an_error(office: Office, data: Desk) -> None:
    office.site.app.state.exporter = Exporter(data.exporter.parts, NoAge())
    operation = await office.cooled(Kind.FULL_EXPORT, PARAMS)
    await office.execute(operation, PARAMS)
    await office.site.reauth("export")
    body = {"operation_id": operation, "recipient": RECIPIENT}
    reply = await office.site.browser.post("/admin/export", body)
    assert (reply.status_code, error_code(reply)) == (503, "EXPORT_FAILED")


async def test_only_the_owner_exports(office: Office) -> None:
    office.world.set_user(role="admin")
    await office.site.reauth("export")
    body = {"operation_id": "00000000-0000-0000-0000-000000000001", "recipient": RECIPIENT}
    assert (await office.site.browser.post("/admin/export", body)).status_code == 403
