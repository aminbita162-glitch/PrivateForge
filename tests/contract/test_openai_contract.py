"""The verdict logic of the owner-run contract script (no network)."""

from __future__ import annotations

from openai_contract import MAX_OUTPUT_TOKENS, payload, shape, verdict

from app.services.providers.base import DomainEvent, Done, ErrorCode, StreamError, TextDelta, Usage

EXPECTED = ["TextDelta", "Usage", "Done"]


def test_the_shape_of_the_fixtures_passes() -> None:
    events: list[DomainEvent] = [TextDelta("o"), TextDelta("k"), Usage(9, 1), Done()]
    assert shape(events) == EXPECTED
    assert verdict(events, EXPECTED)


def test_missing_usage_empty_usage_and_errors_fail() -> None:
    assert not verdict([TextDelta("ok"), Done()], EXPECTED)
    assert not verdict([TextDelta("ok"), Usage(0, 1), Done()], EXPECTED)
    refused = [StreamError(ErrorCode.PROVIDER_AUTH)]
    assert shape(refused) == ["PROVIDER_AUTH"]
    assert not verdict(refused, EXPECTED)


def test_calls_are_tiny() -> None:
    assert payload("m", "responses").max_output_tokens == MAX_OUTPUT_TOKENS == 16
