"""TOTP (RFC 6238: SHA-1, 6 digits, 30 s) with drift window and replay protection (C4)."""

from __future__ import annotations

import base64
import os
from datetime import datetime
from typing import Final

import pyotp

from app.core.crypto.compare import secure_compare

STEP_SECONDS: Final = 30
#: Accepted clock drift in steps, each way.
DRIFT_STEPS: Final = 1
#: RFC 4226 recommends a 160-bit secret.
SECRET_BYTES: Final = 20
ISSUER: Final = "PrivateForge"
CODE_PATTERN: Final = r"^[0-9]{6}$"


def new_secret() -> str:
    return base64.b32encode(os.urandom(SECRET_BYTES)).decode("ascii")


def provisioning_uri(secret: str, account: str) -> str:
    """otpauth:// URI for an authenticator app."""
    return pyotp.TOTP(secret).provisioning_uri(name=account, issuer_name=ISSUER)


def step_at(now: datetime) -> int:
    return int(now.timestamp()) // STEP_SECONDS


def code_at(secret: str, step: int) -> str:
    return pyotp.TOTP(secret).generate_otp(step)


def matching_step(secret: str, code: str, now: datetime, last_step: int) -> int | None:
    """Step of a valid code inside the drift window that is newer than last_step."""
    current = step_at(now)
    found: int | None = None
    for step in range(current - DRIFT_STEPS, current + DRIFT_STEPS + 1):
        if secure_compare(code_at(secret, step), code) and step > last_step:
            found = step
    return found


def consecutive_step(secret: str, first: str, second: str, now: datetime) -> int | None:
    """Enrollment: step of `second` when both codes are valid and directly consecutive."""
    step = matching_step(secret, second, now, last_step=0)
    if step is None or not secure_compare(code_at(secret, step - 1), first):
        return None
    return step
