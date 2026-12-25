"""Structured JSON logging (structlog) with a scrubber processor (P7, R-063, Phase 15 D1).

Fields: ts, level, request_id, route, status, latency (milliseconds), tokens ({in, out}),
sensitivity, redaction_counts, plus the event and its metadata.

Tracebacks and exception messages are never logged (they may carry user content).

The scrubber redacts values of deny-listed keys and any value matching a secret
signature. The signatures are the class S rules of the privacy engine.
Records of the standard logging module (libraries) take the same way, without their text.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any, Final, TextIO

import structlog

from app.core.clock import Clock, SystemClock
from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.detectors.signatures import SignatureDetector
from app.services.privacy.normalize import normalize
from app.services.privacy.ruleset import default_ruleset

REDACTED: Final = "[REDACTED]"

DENY_KEY_PARTS: Final[tuple[str, ...]] = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "session",
    "csrf",
    "credential",
    "private_key",
    "pepper",
    "kek",
    "dek",
    # Content and names of files (D1): never logged, also not by mistake.
    "body",
    "content",
    "prompt",
    "title",
    "header",
    "filename",
    "file_name",
    "email",
)
#: Keys whose names look denied although their values are plain numbers.
COUNT_KEYS: Final = frozenset({"tokens", "redaction_counts"})


def _is_denied_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(part in lowered for part in DENY_KEY_PARTS)


def _is_count(key: object, value: object) -> bool:
    return (
        key in COUNT_KEYS
        and isinstance(value, Mapping)
        and all(type(count) is int for count in value.values())
    )


def scrub_text(text: str) -> str:
    """Replace every secret signature match with the redaction marker."""
    view = normalize(text)
    try:
        found = SignatureDetector(default_ruleset()).detect(view)
    except TimeoutError:
        return REDACTED
    spans = sorted(
        view.original_span(item.start, item.end) for item in found if item.span_class == SpanClass.S
    )
    parts: list[str] = []
    position = 0
    for start, end in spans:
        if start >= position:
            parts += [text[position:start], REDACTED]
        position = max(position, end)
    return "".join([*parts, text[position:]])


def scrub_value(value: object) -> object:
    """Recursively scrub strings, mappings and sequences."""
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, Mapping):
        return {k: (REDACTED if _is_denied_key(k) else scrub_value(v)) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [scrub_value(v) for v in value]
    if isinstance(value, bytes | bytearray):
        return REDACTED
    return value


def scrubber(
    _logger: object, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor: redact deny-listed keys and secret-looking values."""
    for key in list(event_dict.keys()):
        if _is_count(key, event_dict[key]):
            continue
        if _is_denied_key(key):
            event_dict[key] = REDACTED
        else:
            event_dict[key] = scrub_value(event_dict[key])
    return event_dict


def _timestamper(clock: Clock) -> structlog.typing.Processor:
    def add_timestamp(
        _logger: object, _method: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        event_dict["ts"] = clock.now().isoformat(timespec="microseconds")
        return event_dict

    return add_timestamp


class LibraryHandler(logging.Handler):
    """Records of libraries that use the standard logging module, reduced to where they come from.

    Their messages and tracebacks are free text that may quote a request, a statement or a value,
    so neither is written (D1). Without this handler Python prints both to stderr.
    """

    def emit(self, record: logging.LogRecord) -> None:
        error = record.exc_info[0] if record.exc_info else None
        structlog.get_logger("app.library").log(
            record.levelno,
            "library.record",
            logger=record.name,
            where=f"{record.module}:{record.lineno}",
            error_type=None if error is None else error.__name__,
        )


def _adopt_library_records() -> None:
    root = logging.getLogger()
    if not any(isinstance(handler, LibraryHandler) for handler in root.handlers):
        root.addHandler(LibraryHandler())


def configure_logging(stream: TextIO | None = None, clock: Clock | None = None) -> None:
    """Configure structlog to emit one JSON object per line to stream."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            _timestamper(clock or SystemClock()),
            scrubber,
            structlog.processors.JSONRenderer(sort_keys=True),
        ],
        logger_factory=structlog.WriteLoggerFactory(file=stream or sys.stdout),
        wrapper_class=structlog.make_filtering_bound_logger(0),
        cache_logger_on_first_use=False,
    )
    _adopt_library_records()
