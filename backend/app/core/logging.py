"""Structured JSON logging (structlog) with a scrubber processor (P7, R-063).

Tracebacks and exception messages are never logged (they may carry user content).

The scrubber redacts values of deny-listed keys and any value matching a secret
signature. The signature list is a placeholder; Phase 9 extends it.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any, Final, TextIO

import structlog

from app.core.clock import Clock, SystemClock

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
)

SECRET_SIGNATURES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,255}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,255}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{10,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b[a-z][a-z0-9+.-]{0,31}://[^\s/:@]+:[^\s/@]+@"),
)


def _is_denied_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(part in lowered for part in DENY_KEY_PARTS)


def scrub_text(text: str) -> str:
    """Replace every secret signature match with the redaction marker."""
    for pattern in SECRET_SIGNATURES:
        text = pattern.sub(REDACTED, text)
    return text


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
