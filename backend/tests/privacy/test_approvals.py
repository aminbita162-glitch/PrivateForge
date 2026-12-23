"""D3b: single use, 15 minutes, bound to message, file and hash."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest

from app.core.clock import FrozenClock
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.privacy.approvals import (
    VALIDITY,
    ApprovalService,
    ApprovalState,
    Binding,
)
from app.services.router.policy import NeedsApprovalError
from tests.privacy.fakes import MemoryApprovals
from tests.privacy.test_gateway import make_gate

IMAGE = Binding(uuid.UUID(int=1), uuid.UUID(int=2), b"h" * 32)


@pytest.fixture
def approvals(clock: FrozenClock) -> ApprovalService:
    return ApprovalService(MemoryApprovals(), clock, uuid.uuid4)


async def test_an_approval_works_once(approvals: ApprovalService) -> None:
    pending = await approvals.request(IMAGE)
    with pytest.raises(NeedsApprovalError):
        await approvals.consume([IMAGE])
    decided = await approvals.decide(pending.id, approve=True)
    assert (decided.state, decided.decided_at is None) == (ApprovalState.APPROVED, False)
    await approvals.consume([IMAGE])
    assert (await approvals.get(pending.id)).state is ApprovalState.CONSUMED
    with pytest.raises(NeedsApprovalError) as caught:
        await approvals.consume([IMAGE])
    assert (caught.value.status_code, caught.value.code) == (409, "APPROVAL_REQUIRED")


@pytest.mark.parametrize(
    "other",
    [
        replace(IMAGE, sha256=b"x" * 32),
        replace(IMAGE, message_id=uuid.UUID(int=9)),
        replace(IMAGE, file_id=uuid.UUID(int=9)),
    ],
)
async def test_the_binding_must_match(approvals: ApprovalService, other: Binding) -> None:
    await approvals.decide((await approvals.request(IMAGE)).id, approve=True)
    with pytest.raises(NeedsApprovalError):
        await approvals.consume([other])
    # All or nothing: the valid one is not used up by the refused request.
    with pytest.raises(NeedsApprovalError):
        await approvals.consume([IMAGE, other])
    await approvals.consume([IMAGE])


async def test_expiry(approvals: ApprovalService, clock: FrozenClock) -> None:
    open_one, approved = await approvals.request(IMAGE), await approvals.request(IMAGE)
    await approvals.decide(approved.id, approve=True)
    clock.advance(VALIDITY.total_seconds())
    for approval in (open_one, approved):
        assert (await approvals.get(approval.id)).state is ApprovalState.EXPIRED
    with pytest.raises(NeedsApprovalError):
        await approvals.consume([IMAGE])
    with pytest.raises(ApiError) as caught:
        await approvals.decide(open_one.id, approve=True)
    assert caught.value.code == "APPROVAL_NOT_PENDING"


async def test_a_decision_is_final(approvals: ApprovalService) -> None:
    approval = await approvals.request(IMAGE)
    assert (await approvals.decide(approval.id, approve=False)).state is ApprovalState.REJECTED
    with pytest.raises(ApiError) as caught:
        await approvals.decide(approval.id, approve=True)
    assert caught.value.status_code == 409
    with pytest.raises(ApiError) as caught:
        await approvals.get(uuid.uuid4())
    assert caught.value.code == "NOT_FOUND"


async def test_the_gateway_sends_no_image_without_approval(keys: KeyService) -> None:
    gate = make_gate(keys)
    outgoing = replace(await gate.prepare(), images=(IMAGE,))
    with pytest.raises(NeedsApprovalError):
        await gate.gateway.release(outgoing, gate.registry)
    assert gate.egress.records == []
    service = gate.gateway._parts.approvals
    await service.decide((await service.request(IMAGE)).id, approve=True)
    await gate.gateway.release(outgoing, gate.registry)
    assert gate.egress.records[0].sanitized_image_sha256 == (IMAGE.sha256,)
