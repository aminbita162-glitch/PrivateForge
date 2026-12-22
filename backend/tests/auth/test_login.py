"""Login flow, uniform failures, lockout, TOTP rules and first-login setup (C4, G12)."""

from __future__ import annotations

import base64

import pytest

from app.services.auth import totp
from app.services.auth.passwords import Hasher
from app.services.auth.service import MIN_RESPONSE_S
from tests.auth.conftest import EMAIL, Browser, Login, World, error_code

WRONG = "wrong-synthetic-value"


async def first(world: World, browser: Browser, email: str = EMAIL, value: str = "") -> str:
    """Step 1; returns the pre-auth token."""
    body = {"email": email, "password": value or world.password}
    reply = await browser.post("/auth/login", body)
    assert reply.status_code == 200
    return str(reply.json()["token"])


async def test_login_with_both_factors(ready: World, login: Login) -> None:
    browser = await login()
    assert ready.store.actions() == ["login.success"]
    me = await browser.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == EMAIL
    assert me.json()["setup_required"] is False
    assert me.headers["cache-control"] == "no-store"


async def test_step_one_sets_no_cookie_and_stores_only_a_hash(ready: World) -> None:
    browser = ready.browser()
    token = await first(ready, browser)
    assert not browser.http.cookies
    row = next(p for p in ready.store.tables.preauth.values() if p.used_at is None)
    assert token.encode() not in row.token_hash
    assert len(row.token_hash) == 32


async def test_unknown_email_and_wrong_password_are_indistinguishable(
    ready: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    original = Hasher.verify

    async def spy(self: Hasher, stored: str, value: str) -> bool:
        calls.append(stored)
        return await original(self, stored, value)

    monkeypatch.setattr(Hasher, "verify", spy)
    replies = []
    for email in (EMAIL, "nobody@test.invalid"):
        reply = await ready.browser().post("/auth/login", {"email": email, "password": WRONG})
        body = reply.json()
        body["error"].pop("request_id")
        replies.append((reply.status_code, body, sorted(reply.headers)))
    assert replies[0] == replies[1]
    assert replies[0][0] == 401
    # Structural timing assertion: one verification each, with equal Argon2 parameters.
    assert calls == [ready.user().password_hash, ready.auth._hasher.dummy_hash]
    assert calls[0].split("$")[:4] == calls[1].split("$")[:4]
    # Frozen clock: both answers are padded to the same minimum response time.
    assert ready.slept == [MIN_RESPONSE_S, MIN_RESPONSE_S]


async def test_inactive_user_is_treated_as_unknown(ready: World) -> None:
    token = await first(ready, ready.browser())
    ready.set_user(is_active=False)
    reply = await ready.browser().post("/auth/login", {"email": EMAIL, "password": ready.password})
    assert (reply.status_code, error_code(reply)) == (401, "INVALID_CREDENTIALS")
    second = await ready.browser().post("/auth/login/totp", {"token": token, "code": ready.code()})
    assert second.status_code == 401


async def test_lockout_progression(ready: World) -> None:
    """Account key: 5 failures => 1 min, then doubling up to 1 h (injected clock)."""

    async def attempt(index: int, value: str) -> tuple[int, str | None]:
        browser = ready.browser(ip=f"198.51.100.{index}")
        reply = await browser.post("/auth/login", {"email": EMAIL, "password": value})
        return reply.status_code, reply.headers.get("retry-after")

    for index in range(5):
        assert (await attempt(index, WRONG))[0] == 401
    assert ready.store.actions()[-2:] == ["login.failure", "lockout"]
    for number, seconds in enumerate((60, 120, 240, 480, 960, 1920, 3600, 3600)):
        # Locked even with the right password, from any address.
        assert await attempt(100 + number, ready.password) == (429, str(seconds))
        ready.clock.advance(seconds)
        assert (await attempt(150 + number, WRONG))[0] == 401
    ready.clock.advance(3600)
    assert (await attempt(250, ready.password))[0] == 200


async def test_unknown_accounts_lock_in_the_same_way(ready: World) -> None:
    for index in range(6):
        browser = ready.browser(ip=f"198.51.100.{index}")
        reply = await browser.post("/auth/login", {"email": "x@test.invalid", "password": WRONG})
    assert (reply.status_code, reply.headers["retry-after"]) == (429, "60")


async def test_lockout_per_address(ready: World) -> None:
    browser = ready.browser()
    for index in range(5):
        email = f"u{index}@test.invalid"
        reply = await browser.post("/auth/login", {"email": email, "password": WRONG})
        assert reply.status_code == 401
    lockout = ready.store.audit_rows[-1][0]
    assert (lockout.action, lockout.target) == ("lockout", "ip")
    ready.clock.advance(59)  # rate-limit tokens are back, the lock is not over
    locked = await browser.post("/auth/login", {"email": EMAIL, "password": ready.password})
    assert (locked.status_code, locked.headers["retry-after"]) == (429, "1")
    other = ready.browser(ip="198.51.100.9")
    await first(ready, other)


async def test_full_login_clears_the_failure_count(ready: World, login: Login) -> None:
    for _ in range(3):
        await ready.browser().post("/auth/login", {"email": EMAIL, "password": WRONG})
    assert ready.store.tables.throttle
    ready.clock.advance(60)
    await login()
    assert not ready.store.tables.throttle


async def test_password_alone_does_not_clear_the_failure_count(ready: World) -> None:
    browser = ready.browser()
    await browser.post("/auth/login", {"email": EMAIL, "password": WRONG})
    await first(ready, browser)
    assert {count for count, _ in ready.store.tables.throttle.values()} == {1}


async def test_totp_replay_is_rejected(ready: World) -> None:
    code = ready.code()
    for expected in (200, 401):
        browser = ready.browser()
        token = await first(ready, browser)
        reply = await browser.post("/auth/login/totp", {"token": token, "code": code})
        assert reply.status_code == expected


@pytest.mark.parametrize(
    ("offset", "expected"), [(-2, 401), (-1, 200), (0, 200), (1, 200), (2, 401)]
)
async def test_totp_drift_window(ready: World, offset: int, expected: int) -> None:
    browser = ready.browser()
    token = await first(ready, browser)
    reply = await browser.post("/auth/login/totp", {"token": token, "code": ready.code(offset)})
    assert reply.status_code == expected


async def test_an_older_step_is_rejected_after_a_newer_one(ready: World) -> None:
    for offset, expected in ((1, 200), (0, 401)):
        browser = ready.browser()
        body = {"token": await first(ready, browser), "code": ready.code(offset)}
        assert (await browser.post("/auth/login/totp", body)).status_code == expected


async def test_missing_code_is_refused_when_totp_is_enabled(ready: World) -> None:
    browser = ready.browser()
    token = await first(ready, browser)
    reply = await browser.post("/auth/login/totp", {"token": token})
    assert (reply.status_code, error_code(reply)) == (401, "INVALID_CREDENTIALS")
    assert browser.sid is None


async def test_preauth_token_is_single_use(ready: World) -> None:
    browser = ready.browser()
    token = await first(ready, browser)
    for expected in (200, 401):
        reply = await browser.post("/auth/login/totp", {"token": token, "code": ready.code()})
        assert reply.status_code == expected
        ready.clock.advance(30)


async def test_preauth_token_expires(ready: World) -> None:
    browser = ready.browser()
    token = await first(ready, browser)
    ready.clock.advance(300)
    reply = await browser.post("/auth/login/totp", {"token": token, "code": ready.code()})
    assert reply.status_code == 401


@pytest.mark.parametrize(("ip", "agent"), [("198.51.100.1", "ua-1"), ("203.0.113.7", "ua-2")])
async def test_preauth_token_is_bound_to_the_client(ready: World, ip: str, agent: str) -> None:
    token = await first(ready, ready.browser())
    thief = ready.browser(ip=ip, user_agent=agent)
    reply = await thief.post("/auth/login/totp", {"token": token, "code": ready.code()})
    assert (reply.status_code, error_code(reply)) == (401, "INVALID_CREDENTIALS")


async def test_totp_failures_lock_the_account(ready: World) -> None:
    for index in range(5):
        browser = ready.browser(ip=f"198.51.100.{index}")
        token = await first(ready, browser)
        reply = await browser.post("/auth/login/totp", {"token": token, "code": ready.code(-5)})
        assert reply.status_code == 401
    locked = await ready.browser().post("/auth/login", {"email": EMAIL, "password": ready.password})
    assert locked.status_code == 429


async def test_session_fixation_old_token_is_invalid_after_login(
    ready: World, login: Login
) -> None:
    browser = await login()
    old = browser.clone()
    assert (await old.get("/auth/me")).status_code == 200
    await login(browser)
    assert browser.sid != old.sid
    assert (await old.get("/auth/me")).status_code == 401
    assert (await browser.get("/auth/me")).status_code == 200
    assert "session.revoked" in ready.store.actions()


async def test_first_login_forces_password_change_and_enrollment(world: World) -> None:
    await world.add_user(ready=False)
    browser = world.browser()
    reply = await browser.post("/auth/login", {"email": EMAIL, "password": world.password})
    assert reply.json()["totp_required"] is False
    entered = await browser.post("/auth/login/totp", {"token": reply.json()["token"]})
    assert entered.json()["setup_required"] is True

    blocked = await browser.get("/auth/sessions")
    assert (blocked.status_code, error_code(blocked)) == (403, "SETUP_REQUIRED")
    new = "plum-orbit-73-velvet-" + "canyon"
    body = {"current_password": world.password, "new_password": new}
    assert (await browser.post("/auth/password/change", body)).status_code == 204
    assert error_code(await browser.get("/auth/sessions")) == "SETUP_REQUIRED"

    enrolled = await browser.post("/auth/totp/enroll")
    world.totp_secret = enrolled.json()["secret"]
    assert enrolled.json()["otpauth_uri"].startswith("otpauth://totp/PrivateForge:")
    stored = world.user().totp_secret_enc
    assert stored is not None
    assert world.totp_secret.encode() not in stored.blob
    assert world.user().totp_enabled is False

    now = world.code()
    for pair in ((now, now), (world.code(-2), now), (world.code(-3), world.code(-2))):
        bad = {"first_code": pair[0], "second_code": pair[1]}
        assert error_code(await browser.post("/auth/totp/verify", bad)) == "TOTP_CODES_REJECTED"
    good = {"first_code": world.code(-1), "second_code": now}
    done = await browser.post("/auth/totp/verify", good)
    codes = done.json()["recovery_codes"]
    assert len(set(codes)) == 10
    hashes = [value for _, value, _ in world.store.tables.codes.values()]
    assert len(hashes) == 10
    assert all(value.startswith("$argon2id$") for value in hashes)
    assert (await browser.get("/auth/sessions")).status_code == 200
    assert world.store.actions() == ["login.success", "credential.changed", "totp.enabled"]

    for path, payload in (("/auth/totp/enroll", None), ("/auth/totp/verify", good)):
        assert (await browser.post(path, payload)).status_code == 409


async def test_password_change_rules(ready: World, login: Login) -> None:
    browser = await login()
    other = await login(ready.browser(ip="198.51.100.3"))

    async def change(current: str, new: str) -> tuple[int, object]:
        body = {"current_password": current, "new_password": new}
        reply = await browser.post("/auth/password/change", body)
        return reply.status_code, reply.json()["error"].get("details") if reply.content else None

    assert (await change(WRONG, "x"))[0] == 401
    assert await change(ready.password, "short") == (422, ["TOO_SHORT", "WEAK"])
    assert await change(ready.password, ready.password) == (422, ["UNCHANGED"])
    assert (await change(ready.password, "plum-orbit-73-velvet-canyon"))[0] == 204
    assert (await browser.get("/auth/me")).status_code == 200
    assert (await other.get("/auth/me")).status_code == 401


async def test_validation_errors_do_not_echo_values(ready: World) -> None:
    canary = "canary-value-" * 200
    reply = await ready.browser().post("/auth/login", {"email": EMAIL, "password": canary})
    assert reply.status_code == 422
    assert "canary" not in reply.text


def test_totp_known_vector() -> None:
    """RFC 6238 appendix B, SHA-1, T=59 s (last six digits)."""
    secret = base64.b32encode(b"1234567890" * 2).decode()
    assert totp.code_at(secret, 1) == "287082"


async def test_a_parallel_enrollment_step_cannot_be_reused(world: World) -> None:
    """A step already consumed elsewhere is refused at enrollment too."""
    await world.add_user(ready=True)
    browser = world.browser()
    token = (await browser.post("/auth/login", {"email": EMAIL, "password": world.password})).json()
    await browser.post("/auth/login/totp", {"token": token["token"]})
    enrolled = await browser.post("/auth/totp/enroll")
    world.totp_secret = enrolled.json()["secret"]
    world.set_user(totp_last_step=totp.step_at(world.clock.now()))
    body = {"first_code": world.code(-1), "second_code": world.code()}
    assert error_code(await browser.post("/auth/totp/verify", body)) == "TOTP_CODES_REJECTED"
