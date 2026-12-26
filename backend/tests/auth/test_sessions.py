"""Sessions: cookies, expiry, rotation, CSRF, Origin, re-auth and recovery (G13, G16)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

import pytest
from fastapi import Depends

from app.api.cookies import CSRF_COOKIE, SESSION_COOKIE
from app.api.deps import CSRF_HEADER, require_reauth, require_role
from app.services.auth import recovery
from app.services.auth.service import ReauthScope
from app.services.auth.sessions import Principal
from app.services.auth.tokens import csrf_token, token_hash
from tests.auth.conftest import EMAIL, ORIGIN, Browser, Login, World, error_code


async def reauth(world: World, browser: Browser, scope: str = "revoke_other_session") -> None:
    body = {"password": world.password, "totp_code": world.code(), "scope": scope}
    reply = await browser.post("/auth/reauth", body)
    assert reply.status_code == 200
    world.clock.advance(30)


async def status(browser: Browser) -> int:
    return (await browser.get("/auth/me")).status_code


async def test_cookie_attributes_and_stored_hash(ready: World) -> None:
    browser = ready.browser()
    step = await browser.post("/auth/login", {"email": EMAIL, "password": ready.password})
    body = {"token": step.json()["token"], "code": ready.code()}
    reply = await browser.post("/auth/login/totp", body)
    cookies = {value.split("=", 1)[0]: value for value in reply.headers.get_list("set-cookie")}
    assert set(cookies) == {SESSION_COOKIE, CSRF_COOKIE}
    for value in cookies.values():
        assert "; Path=/; Secure; SameSite=Strict" in value
        assert "Domain" not in value
    assert "HttpOnly" in cookies[SESSION_COOKIE]
    assert "HttpOnly" not in cookies[CSRF_COOKIE]
    assert browser.sid is not None
    session = next(s for s in ready.store.tables.sessions.values() if s.revoked_at is None)
    assert session.token_hash == token_hash(browser.sid)
    assert browser.csrf == csrf_token(session.csrf_seed, session.id)


async def test_no_session_and_unknown_token(ready: World) -> None:
    browser = ready.browser()
    assert await status(browser) == 401
    browser.http.cookies.set(SESSION_COOKIE, "unknown", domain="pf.test")
    reply = await browser.get("/auth/me")
    assert (reply.status_code, error_code(reply)) == (401, "UNAUTHENTICATED")
    assert "set-cookie" not in reply.headers


async def test_idle_expiry(ready: World, login: Login) -> None:
    browser = await login()
    ready.clock.advance(29 * 60)
    assert await status(browser) == 200
    ready.clock.advance(29 * 60)
    assert await status(browser) == 200
    ready.clock.advance(30 * 60)
    assert await status(browser) == 401


async def test_a_clock_that_goes_back_ends_the_session(ready: World, login: Login) -> None:
    """CH-9: otherwise both expiry times would lie further away than allowed."""
    browser = await login()
    ready.clock.drift(-60)
    assert await status(browser) == 200, "a correction of seconds is normal"
    ready.clock.drift(-3600)
    assert await status(browser) == 401


async def test_a_clock_that_jumps_ahead_ends_the_session(ready: World, login: Login) -> None:
    browser = await login()
    ready.clock.drift(31 * 60)
    assert await status(browser) == 401


async def test_absolute_expiry(ready: World, login: Login) -> None:
    browser = await login()
    elapsed = 30
    while elapsed + 1500 < 7 * 24 * 3600:
        ready.clock.advance(1500)
        elapsed += 1500
        assert await status(browser) == 200
    ready.clock.advance(7 * 24 * 3600 - elapsed)
    assert await status(browser) == 401


async def test_rotation_every_15_minutes_with_grace(ready: World, login: Login) -> None:
    browser = await login()
    ready.clock.advance(14 * 60)
    before = browser.sid
    await browser.get("/auth/me")
    assert browser.sid == before
    ready.clock.advance(60)
    parallel = browser.clone()
    csrf = browser.csrf
    assert await status(browser) == 200
    assert browser.sid != before
    assert browser.csrf == csrf
    # The replaced token works for 30 s and never receives a cookie.
    late = await parallel.get("/auth/me")
    assert late.status_code == 200
    assert "set-cookie" not in late.headers
    ready.clock.advance(29)
    assert await status(parallel) == 200
    ready.clock.advance(1)
    assert await status(parallel) == 401
    assert await status(browser) == 200


async def test_parallel_requests_rotate_once(ready: World, login: Login) -> None:
    browser = await login()
    ready.clock.advance(15 * 60)
    twins = [browser.clone() for _ in range(5)]
    replies = await asyncio.gather(*(twin.get("/auth/me") for twin in twins))
    assert [reply.status_code for reply in replies] == [200] * 5
    assert sum("set-cookie" in reply.headers for reply in replies) == 1


async def test_rotated_cookie_is_sent_with_an_error_response(ready: World, login: Login) -> None:
    browser = await login()
    ready.clock.advance(15 * 60)
    before = browser.sid
    reply = await browser.send("DELETE", f"/auth/sessions/{uuid.uuid4()}")
    assert reply.status_code == 404
    assert browser.sid != before
    ready.clock.advance(31)
    assert await status(browser) == 200


async def test_grace_ends_with_the_session(ready: World, login: Login) -> None:
    browser = await login()
    ready.clock.advance(15 * 60)
    parallel = browser.clone()
    await browser.get("/auth/me")
    assert (await browser.post("/auth/logout")).status_code == 204
    assert await status(parallel) == 401


async def test_logout_revokes_on_the_server(ready: World, login: Login) -> None:
    browser = await login()
    stolen = browser.clone()
    reply = await browser.post("/auth/logout")
    assert reply.status_code == 204
    assert all("Max-Age=0" in value for value in reply.headers.get_list("set-cookie"))
    assert browser.sid is None
    assert await status(stolen) == 401


async def test_deactivated_user_loses_the_session(ready: World, login: Login) -> None:
    browser = await login()
    ready.set_user(is_active=False)
    assert await status(browser) == 401


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({CSRF_HEADER: None}, "CSRF_REJECTED"),
        ({CSRF_HEADER: "0" * 64}, "CSRF_REJECTED"),
        ({"Origin": None}, "ORIGIN_REJECTED"),
        ({"Origin": "https://evil.test"}, "ORIGIN_REJECTED"),
        ({"Origin": "http://pf.test"}, "ORIGIN_REJECTED"),
        ({"Origin": "null"}, "ORIGIN_REJECTED"),
        ({"Sec-Fetch-Site": "cross-site"}, "ORIGIN_REJECTED"),
        ({"Sec-Fetch-Site": "same-site"}, "ORIGIN_REJECTED"),
    ],
)
async def test_csrf_and_origin_rejections(
    ready: World, login: Login, headers: dict[str, str | None], code: str
) -> None:
    browser = await login()
    reply = await browser.send("POST", "/auth/logout", headers=headers)
    assert (reply.status_code, error_code(reply)) == (403, code)
    assert await status(browser) == 200


async def test_csrf_token_of_another_session_is_rejected(ready: World, login: Login) -> None:
    browser = await login()
    other = await login(ready.browser(ip="198.51.100.3"))
    reply = await browser.send("POST", "/auth/logout", headers={CSRF_HEADER: other.csrf})
    assert error_code(reply) == "CSRF_REJECTED"


async def test_valid_csrf_without_sec_fetch_site(ready: World, login: Login) -> None:
    browser = await login()
    reply = await browser.send("POST", "/auth/logout", headers={"Sec-Fetch-Site": None})
    assert reply.status_code == 204


async def test_login_needs_the_own_origin(ready: World) -> None:
    body = {"email": EMAIL, "password": ready.password}
    reply = await ready.browser().send(
        "POST", "/auth/login", body, headers={"Origin": "https://evil.test"}
    )
    assert error_code(reply) == "ORIGIN_REJECTED"
    assert ORIGIN == "https://pf.test"


async def test_revoke_another_session_needs_reauth_once(ready: World, login: Login) -> None:
    browser = await login()
    others = [await login(ready.browser(ip=f"198.51.100.{i}")) for i in range(2)]
    rows = (await browser.get("/auth/sessions")).json()["sessions"]
    assert [row["current"] for row in rows] == [True, False, False]
    targets = [f"/auth/sessions/{row['id']}" for row in rows if not row["current"]]

    denied = await browser.send("DELETE", targets[0])
    assert (denied.status_code, error_code(denied)) == (403, "REAUTH_REQUIRED")
    await reauth(ready, browser)
    assert (await browser.send("DELETE", targets[0])).status_code == 204
    assert [await status(other) for other in others] == [401, 200]
    # Single use: the second revocation needs a new re-authentication.
    assert error_code(await browser.send("DELETE", targets[1])) == "REAUTH_REQUIRED"
    assert (await browser.send("DELETE", targets[0])).status_code == 404
    assert "reauth.success" in ready.store.actions()


async def test_reauth_scope_must_match_and_expires(ready: World, login: Login) -> None:
    browser = await login()
    await login(ready.browser(ip="198.51.100.3"))
    rows = (await browser.get("/auth/sessions")).json()["sessions"]
    target = next(f"/auth/sessions/{row['id']}" for row in rows if not row["current"])
    await reauth(ready, browser, scope="export")
    assert error_code(await browser.send("DELETE", target)) == "REAUTH_REQUIRED"
    await reauth(ready, browser)
    ready.clock.advance(270)
    assert error_code(await browser.send("DELETE", target)) == "REAUTH_REQUIRED"


async def test_reauth_rotates_and_the_old_token_is_not_elevated(ready: World, login: Login) -> None:
    browser = await login()
    await login(ready.browser(ip="198.51.100.3"))
    rows = (await browser.get("/auth/sessions")).json()["sessions"]
    target = next(f"/auth/sessions/{row['id']}" for row in rows if not row["current"])
    stolen = browser.clone()
    body = {"password": ready.password, "totp_code": ready.code(), "scope": "revoke_other_session"}
    assert (await browser.post("/auth/reauth", body)).status_code == 200
    assert browser.sid != stolen.sid
    assert await status(stolen) == 200
    assert error_code(await stolen.send("DELETE", target)) == "REAUTH_REQUIRED"
    assert (await browser.send("DELETE", target)).status_code == 204


async def test_reauth_rejects_wrong_factors_and_locks(ready: World, login: Login) -> None:
    browser = await login()
    good = {"password": ready.password, "totp_code": ready.code(), "scope": "purge"}
    wrong = "wrong-synthetic-value"
    bad = [{**good, "password": wrong}, {**good, "totp_code": ready.code(-5)}]
    for body in [*bad, *bad, bad[0]]:
        reply = await browser.post("/auth/reauth", body)
        assert (reply.status_code, error_code(reply)) == (401, "INVALID_CREDENTIALS")
    assert (await browser.post("/auth/reauth", good)).status_code == 429
    assert ready.store.actions().count("reauth.failure") == 5
    unknown = await browser.post("/auth/reauth", {**good, "scope": "everything"})
    assert unknown.status_code == 422


async def test_revoking_the_own_session_is_a_logout(ready: World, login: Login) -> None:
    browser = await login()
    rows = (await browser.get("/auth/sessions")).json()["sessions"]
    assert (await browser.send("DELETE", f"/auth/sessions/{rows[0]['id']}")).status_code == 204
    assert browser.sid is None


async def test_recovery_side_effects(ready: World, login: Login) -> None:
    browser = await login()
    pending = ready.browser(ip="198.51.100.8")
    step = await pending.post("/auth/login", {"email": EMAIL, "password": ready.password})
    code = recovery.new_codes()[0]
    stored = await ready.auth._hasher.hash(recovery.canonical(code))
    async with ready.store.begin() as tx:
        await tx.replace_recovery_codes(ready.user().id, [stored])
    body = {"email": EMAIL, "password": ready.password, "recovery_code": code.lower()}
    fresh = ready.browser(ip="198.51.100.9")
    for changed in ({"recovery_code": "AAAAA"}, {"password": "wrong-synthetic-value"}):
        reply = await fresh.post("/auth/recovery/use", {**body, **changed})
        assert (reply.status_code, error_code(reply)) == (401, "INVALID_CREDENTIALS")
    assert (await fresh.post("/auth/recovery/use", body)).status_code == 204

    user = ready.user()
    assert (user.totp_enabled, user.totp_secret_enc) == (False, None)
    assert await status(browser) == 401
    assert ready.store.actions()[-2:] == ["recovery.used", "session.revoked"]
    # A pre-auth token from before the recovery is void.
    entered = await pending.post("/auth/login/totp", {"token": step.json()["token"]})
    assert entered.status_code == 401
    # The code is spent and the next login must enroll again.
    assert (await fresh.post("/auth/recovery/use", body)).status_code == 401
    again = await fresh.post("/auth/login", {"email": EMAIL, "password": ready.password})
    assert again.json()["totp_required"] is False
    session = await fresh.post("/auth/login/totp", {"token": again.json()["token"]})
    assert session.json()["setup_required"] is True


async def test_role_guard_and_reauth_dependency(ready: World, login: Login) -> None:
    @ready.app.get("/api/v1/test-admin")
    async def admin(
        principal: Annotated[Principal, Depends(require_role("owner", "admin"))],
    ) -> str:
        return principal.user.role

    @ready.app.post("/api/v1/test-purge", dependencies=[Depends(require_reauth(ReauthScope.PURGE))])
    async def purge() -> str:
        return "done"

    browser = await login()
    assert (await browser.get("/test-admin")).json() == "owner"
    assert error_code(await browser.post("/test-purge")) == "REAUTH_REQUIRED"
    await reauth(ready, browser, scope="purge")
    assert (await browser.post("/test-purge")).json() == "done"
    ready.set_user(role="user")
    denied = await browser.get("/test-admin")
    assert (denied.status_code, error_code(denied)) == (403, "FORBIDDEN")
