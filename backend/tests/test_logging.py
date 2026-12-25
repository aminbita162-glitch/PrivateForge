from __future__ import annotations

import io
import json
import logging
import string
from datetime import UTC, datetime

import structlog
from hypothesis import given
from hypothesis import strategies as st

from app.core.clock import FrozenClock
from app.core.logging import REDACTED, configure_logging, scrub_text, scrub_value

# Secret-shaped values are assembled at test time: valid format, invalid value (R-013).
upper_alnum = st.text(alphabet=string.ascii_uppercase + string.digits, min_size=16, max_size=16)
alnum = st.text(alphabet=string.ascii_letters + string.digits, min_size=40, max_size=60)
urlsafe = st.text(alphabet=string.ascii_letters + string.digits + "-_", min_size=24, max_size=48)


DENIED = ("password", "api_key", "Authorization", "session_id")


def _emit(**fields: object) -> dict[str, object]:
    stream = io.StringIO()
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    configure_logging(stream=stream, clock=clock)
    structlog.get_logger("test").info("probe", **fields)
    record: dict[str, object] = json.loads(stream.getvalue().strip())
    return record


def test_records_are_json_with_injected_timestamp() -> None:
    record = _emit(value=1)
    assert record == {
        "event": "probe",
        "level": "info",
        "ts": "2026-01-01T00:00:00.000000+00:00",
        "value": 1,
    }


def test_counts_are_logged_and_nothing_else_under_their_names() -> None:
    record = _emit(tokens={"in": 3, "out": 4}, redaction_counts={"password": 1, "EMAIL": 2})
    assert record["tokens"] == {"in": 3, "out": 4}
    assert record["redaction_counts"] == {"password": 1, "EMAIL": 2}
    assert _emit(tokens="value-1")["tokens"] == REDACTED
    assert _emit(tokens={"in": "value-1"})["tokens"] == REDACTED


def test_content_and_names_are_never_logged() -> None:
    names = ("body", "content", "title", "file_name", "filename", "headers", "system_prompt")
    record = _emit(**dict.fromkeys(names, "PFCANARY"), nested=[{"title": "PFCANARY"}])
    assert "PFCANARY" not in json.dumps(record)


def test_deny_listed_keys_are_redacted() -> None:
    values = {name: f"value-{index}" for index, name in enumerate(DENIED, start=1)}
    record = _emit(**values, nested={"refresh_token": "value-9", "ok": "visible"})
    for key in DENIED:
        assert record[key] == REDACTED
    assert record["nested"] == {"refresh_token": REDACTED, "ok": "visible"}


@given(suffix=upper_alnum, gh=alnum, sk=urlsafe)
def test_secret_signatures_are_redacted_in_values(suffix: str, gh: str, sk: str) -> None:
    samples = [
        "AKIA" + suffix,
        "ghp_" + gh[:36],
        "github_pat_" + gh[:30],
        "xoxb-" + sk,
        "sk_live_" + gh[:24],
        "sk-ant-" + sk,
        "sk-proj-" + sk,
        "AIza" + (gh + gh)[:35],
        "eyJ" + sk + "." + sk + "." + sk,
        "Bearer " + sk,
        "postgresql://user:" + sk + "@db:5432/x",
    ]
    for sample in samples:
        text = f"before {sample} after"
        scrubbed = scrub_text(text)
        assert sample not in scrubbed
        assert REDACTED in scrubbed
        assert scrubbed.startswith("before ")
    record = _emit(message="\n".join(samples), items=samples)
    serialized = json.dumps(record)
    for sample in samples:
        assert sample not in serialized


def test_pem_header_is_redacted() -> None:
    header = "-----BEGIN " + "PRIVATE KEY-----"
    assert header not in scrub_text(header + "\nMIIB")


def test_plain_text_is_unchanged() -> None:
    assert scrub_text("hello world 12345") == "hello world 12345"


def test_scrub_value_handles_containers_and_bytes() -> None:
    assert scrub_value(("a", b"raw")) == ["a", REDACTED]
    assert scrub_value({"token": 1, 2: "x"}) == {"token": REDACTED, 2: "x"}
    assert scrub_value(7) == 7


def test_records_of_libraries_keep_their_place_and_lose_their_text() -> None:
    stream = io.StringIO()
    configure_logging(stream=stream)
    configure_logging(stream=stream)
    library = logging.getLogger("uvicorn.error")
    try:
        message = "PFCANARY in the exception"
        raise ValueError(message)
    except ValueError:
        library.exception("PFCANARY %s", "PFCANARY in an argument")
    library.info("below the level of the root logger")
    [line] = stream.getvalue().splitlines()
    record = json.loads(line)
    assert "PFCANARY" not in line
    assert record["event"] == "library.record"
    assert (record["logger"], record["level"]) == ("uvicorn.error", "error")
    assert record["error_type"] == "ValueError"
    assert record["where"].startswith("test_logging:")
