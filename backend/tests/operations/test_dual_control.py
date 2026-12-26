"""The state machine of dual control (G42): cooldown, cancel, signature, replay, parameters."""

from __future__ import annotations

import os
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass, replace
from datetime import timedelta

import pytest

from app.core.clock import FrozenClock
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.operations.model import (
    COOLDOWN,
    PHRASES,
    VALID_FOR,
    BackupParams,
    ExportParams,
    Kind,
    NoParams,
    OperationRecord,
    Params,
    ParamsError,
    State,
    parse_params,
)
from app.services.operations.service import DualControl
from app.services.usersettings import UserSettingsService
from tests.core.crypto.fakes import MemoryKeyStore
from tests.operations.fakes import MemoryOperationStore, OfflineKey
from tests.voice.fakes import MemorySettings

USER = uuid.uuid4()
NONE = NoParams()
RECIPIENT = "age1" + "q" * 58
KINDS: dict[Kind, Params] = {
    Kind.GLOBAL_PURGE: NONE,
    Kind.KEK_ROTATION: NONE,
    Kind.FULL_EXPORT: ExportParams(recipient=RECIPIENT),
    Kind.ESCROW_REGENERATION: NONE,
    Kind.BACKUP_POLICY: BackupParams(keep_daily=14, keep_weekly=8, keep_monthly=12),
    Kind.TOTP_DISABLE: NONE,
}


@dataclass
class Desk:
    control: DualControl
    store: MemoryOperationStore
    clock: FrozenClock
    key: OfflineKey

    async def request(self, kind: Kind = Kind.GLOBAL_PURGE) -> OperationRecord:
        return await self.control.request(USER, kind, KINDS[kind], PHRASES[kind])

    async def authorized(self, kind: Kind = Kind.GLOBAL_PURGE) -> OperationRecord:
        row = await self.request(kind)
        self.clock.advance(COOLDOWN.total_seconds())
        await self.authorize(row)
        return row

    async def authorize(self, row: OperationRecord, signature: str | None = None) -> None:
        signed = signature or self.key.sign(row.message)
        await self.control.authorize(row.id, KINDS[Kind(row.kind)], signed, USER)

    def state(self, row: OperationRecord) -> str:
        return self.store.rows[row.id].state


@pytest.fixture
async def desk(clock: FrozenClock) -> Desk:
    keys = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await keys.initialize(kek)
    await keys.unlock(bytearray(kek))
    settings = UserSettingsService(MemorySettings(), keys)
    key, store = OfflineKey(), MemoryOperationStore()
    await settings.set_offline_key(USER, key.public.text)
    return Desk(DualControl(store, settings, store, clock, uuid.uuid4), store, clock, key)


async def refused(code: str, call: Awaitable[object]) -> ApiError:
    with pytest.raises(ApiError) as caught:
        await call
    assert caught.value.code == code
    return caught.value


def test_every_kind_has_a_phrase_of_its_own() -> None:
    assert set(PHRASES) == set(KINDS) == set(Kind)
    assert len(set(PHRASES.values())) == len(Kind)


@pytest.mark.parametrize("kind", list(Kind))
async def test_the_whole_way(desk: Desk, kind: Kind) -> None:
    row = await desk.authorized(kind)
    assert desk.state(row) == State.AUTHORIZED
    assert not await desk.control.executed(row.id, kind, KINDS[kind])
    await desk.control.claim(row.id, kind, KINDS[kind], actor=USER)
    assert desk.state(row) == State.EXECUTED
    assert await desk.control.executed(row.id, kind, KINDS[kind])
    assert desk.store.actions == [
        "operation.requested",
        "operation.authorized",
        "operation.executed",
    ]
    assert {event.target for event in desk.store.events} == {f"{kind.value}:{row.id}"}


async def test_the_cooldown_cannot_be_shortened(desk: Desk) -> None:
    row = await desk.request()
    assert row.executes_at - row.requested_at == timedelta(hours=24)
    desk.clock.advance(COOLDOWN.total_seconds() - 1)
    error = await refused("COOLDOWN_ACTIVE", desk.authorize(row))
    assert error.details == {"executes_at": row.executes_at.isoformat()}
    assert desk.state(row) == State.PENDING
    await refused("OPERATION_STATE", desk.control.claim(row.id, Kind.GLOBAL_PURGE, NONE))
    desk.clock.advance(1)
    await desk.authorize(row)


async def test_it_can_be_cancelled_before_and_after_the_authorization(desk: Desk) -> None:
    first = await desk.request()
    await desk.control.cancel(first.id, USER)
    desk.clock.advance(COOLDOWN.total_seconds())
    await refused("OPERATION_STATE", desk.authorize(first))
    second = await desk.authorized()
    await desk.control.cancel(second.id, None)
    await refused("OPERATION_STATE", desk.control.claim(second.id, Kind.GLOBAL_PURGE, NONE))
    await refused("OPERATION_STATE", desk.control.cancel(second.id, USER))
    assert [desk.state(row) for row in (first, second)] == [State.CANCELLED] * 2


async def test_only_the_registered_key_signs(desk: Desk) -> None:
    row = await desk.request()
    desk.clock.advance(COOLDOWN.total_seconds())
    for signature in (OfflineKey().sign(row.message), desk.key.sign(b"x"), "garbage"):
        await refused("SIGNATURE_INVALID", desk.authorize(row, signature))
    assert desk.state(row) == State.PENDING
    assert desk.store.actions[1:] == ["operation.rejected"] * 3


async def test_a_used_nonce_is_worth_nothing(desk: Desk) -> None:
    row = await desk.authorized()
    signature = desk.key.sign(row.message)
    await desk.control.claim(row.id, Kind.GLOBAL_PURGE, NONE)
    await refused("OPERATION_STATE", desk.authorize(row, signature))
    await refused("OPERATION_STATE", desk.control.claim(row.id, Kind.GLOBAL_PURGE, NONE))
    again = await desk.request()
    assert again.nonce != row.nonce
    desk.clock.advance(COOLDOWN.total_seconds())
    await refused("SIGNATURE_INVALID", desk.authorize(again, signature))


async def test_the_parameters_are_part_of_the_approval(desk: Desk) -> None:
    kind = Kind.FULL_EXPORT
    row = await desk.request(kind)
    desk.clock.advance(COOLDOWN.total_seconds())
    other = ExportParams(recipient="age1" + "p" * 58)
    signature = desk.key.sign(row.message)
    await refused("PARAMS_MISMATCH", desk.control.authorize(row.id, other, signature, USER))
    await desk.authorize(row)
    await refused("PARAMS_MISMATCH", desk.control.claim(row.id, kind, other))
    await refused("OPERATION_KIND", desk.control.claim(row.id, Kind.GLOBAL_PURGE, NONE))
    assert desk.state(row) == State.AUTHORIZED
    await desk.control.claim(row.id, kind, KINDS[kind])
    assert not await desk.control.executed(row.id, kind, other)


async def test_a_row_that_was_only_marked_is_not_claimed(desk: Desk) -> None:
    """Whoever can write to the table still has no signature."""
    row = await desk.request()
    for signature in (None, b"garbage", OfflineKey().sign(row.message).encode()):
        forged = replace(row, state=State.AUTHORIZED.value, signature=signature)
        desk.store.rows[row.id] = forged
        await refused("SIGNATURE_INVALID", desk.control.claim(row.id, Kind.GLOBAL_PURGE, NONE))


async def test_it_expires(desk: Desk) -> None:
    waiting = await desk.request()
    desk.clock.advance((COOLDOWN + VALID_FOR).total_seconds())
    await refused("OPERATION_STATE", desk.authorize(waiting))
    ready = await desk.authorized(Kind.TOTP_DISABLE)
    desk.clock.advance(VALID_FOR.total_seconds())
    assert {row.state for row in await desk.control.all()} == {State.EXPIRED}
    await refused("OPERATION_STATE", desk.control.claim(ready.id, Kind.TOTP_DISABLE, NONE))
    assert desk.store.actions.count("operation.expired") == 2


async def test_what_a_request_needs(desk: Desk) -> None:
    control = desk.control
    wrong = control.request(USER, Kind.GLOBAL_PURGE, NONE, PHRASES[Kind.TOTP_DISABLE])
    await refused("CONFIRMATION_WRONG", wrong)
    phrase = PHRASES[Kind.GLOBAL_PURGE]
    stranger = control.request(uuid.uuid4(), Kind.GLOBAL_PURGE, NONE, phrase)
    await refused("OFFLINE_KEY_MISSING", stranger)
    await desk.request()
    await refused("OPERATION_OPEN", desk.request())
    await desk.request(Kind.TOTP_DISABLE)
    await refused("NOT_FOUND", control.cancel(uuid.uuid4(), USER))


async def test_break_glass_works_on_the_host_only(desk: Desk) -> None:
    control, kind = desk.control, Kind.GLOBAL_PURGE
    await refused("CONFIRMATION_WRONG", control.break_glass(USER, kind, NONE, "yes"))
    row = await control.break_glass(USER, kind, NONE, PHRASES[kind])
    assert desk.store.actions == ["break_glass.used"]
    await refused("OPERATION_OPEN", control.break_glass(USER, kind, NONE, PHRASES[kind]))
    await refused("SIGNATURE_INVALID", control.claim(row.id, kind, NONE, actor=USER))
    await control.claim(row.id, kind, NONE, host=True)
    await refused("OPERATION_STATE", control.claim(row.id, kind, NONE, host=True))
    policy = Kind.BACKUP_POLICY
    row = await control.break_glass(USER, policy, KINDS[policy], PHRASES[policy])
    other = BackupParams(keep_daily=1, keep_weekly=0, keep_monthly=0)
    await refused("PARAMS_MISMATCH", control.claim(row.id, policy, other, host=True))


@pytest.mark.parametrize("kind", [Kind.KEK_ROTATION, Kind.ESCROW_REGENERATION, Kind.TOTP_DISABLE])
async def test_the_escrow_warning_comes_back(desk: Desk, kind: Kind) -> None:
    settings = desk.control.settings
    stored = (await settings._stored(USER)).model_copy(update={"escrow_confirmed": True})
    assert isinstance(settings.rows, MemorySettings)
    await settings.rows.put(settings.keys, USER, stored.model_dump(mode="json"))
    row = await desk.authorized(kind)
    await desk.control.claim(row.id, kind, NONE)
    assert (await settings.get(USER)).escrow_confirmed is (kind is Kind.TOTP_DISABLE)
    assert await desk.control.public_key(USER) == desk.key.public


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        (Kind.GLOBAL_PURGE, {"x": 1}),
        (Kind.FULL_EXPORT, {}),
        (Kind.FULL_EXPORT, {"recipient": "AGE-SECRET-KEY-1"}),
        (Kind.FULL_EXPORT, {"recipient": f"{RECIPIENT} -o /tmp/x"}),
        (Kind.BACKUP_POLICY, {"keep_daily": 0, "keep_weekly": 0, "keep_monthly": 0}),
        (
            Kind.BACKUP_POLICY,
            {"keep_daily": 1, "keep_weekly": 0, "keep_monthly": 0, "offsite": "$(x)"},
        ),
    ],
)
def test_unusable_parameters(kind: Kind, values: dict[str, object]) -> None:
    with pytest.raises(ParamsError):
        parse_params(kind, values)
