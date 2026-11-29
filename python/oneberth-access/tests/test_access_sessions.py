# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The session in a sealed cookie: load, save and end, on a bare request."""

from __future__ import annotations

import secrets
from typing import Any

import pytest
from starlette.requests import Request

from oneberth_access._cookies import MAX_COOKIE, PENDING_KEY, Pending, Seal
from oneberth_access._sessions import CookieSessions, Session, Sessions

COOKIE = "oneberth_access_8000"
ISSUER = "https://idp.example.test/realms/test"
SECRET = "s" * 32


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


def sessions(clock: Clock, *, issuer: str = ISSUER, secret: str = SECRET) -> Sessions:
    return CookieSessions(
        Seal(secret), cookie=COOKIE, issuer=issuer, session_hours=8, clock=clock
    )


def request(cookie: str | None = None) -> Request:
    headers = [] if cookie is None else [(b"cookie", f"{COOKIE}={cookie}".encode())]
    pending: Pending = {}
    return Request(
        {"type": "http", "method": "GET", "headers": headers, PENDING_KEY: pending}
    )


def pending(of: Request) -> Pending:
    found: Pending = of.scope[PENDING_KEY]
    return found


def a_session(clock: Clock, **changes: Any) -> Session:
    return {
        "claims": {"iss": ISSUER, "sub": "person-1", "name": "Ada"},
        "groups": ["staff"],
        "refresh": "a refresh token",
        "checked": clock.now,
        "end": clock.now + 3600,
    } | changes


async def saved(store: Sessions, session: Session) -> str:
    """The cookie's value that ``save`` asks the answer to set."""
    answer = request()
    await store.save(answer, session)
    value, _, _ = pending(answer)[COOKIE]
    return value


async def test_a_saved_session_loads(clock: Clock) -> None:
    store = sessions(clock)
    session = a_session(clock)

    assert await store.load(request(await saved(store, session))) == session


async def test_save_sets_a_strict_cookie_until_the_end(clock: Clock) -> None:
    answer = request()

    await sessions(clock).save(answer, a_session(clock))

    value, seconds, same_site = pending(answer)[COOKIE]
    assert value.startswith("gAAAA")
    assert (seconds, same_site) == (3600, "Strict")


async def test_end_clears_the_cookie(clock: Clock) -> None:
    answer = request("anything")

    await sessions(clock).end(answer)

    assert pending(answer) == {COOKIE: ("", 0, "Strict")}


async def test_a_request_without_the_cookie_has_no_session(clock: Clock) -> None:
    assert await sessions(clock).load(request()) is None
    assert await sessions(clock).load(request("junk")) is None


async def test_a_session_past_its_end_is_no_session(clock: Clock) -> None:
    store = sessions(clock)
    value = await saved(store, a_session(clock))

    clock.now += 3600

    assert await store.load(request(value)) is None


async def test_a_cookie_older_than_the_longest_life_is_no_session(clock: Clock) -> None:
    store = sessions(clock)
    value = await saved(store, a_session(clock, end=clock.now + 100 * 3600))

    # The seal's own age is read from the real time: the cookie is sealed now.
    assert await store.load(request(value)) is not None
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("time.time", lambda: clock.now + 9 * 3600)
        assert await store.load(request(value)) is None


async def test_a_session_of_another_issuer_is_no_session(clock: Clock) -> None:
    value = await saved(sessions(clock), a_session(clock))

    other = sessions(clock, issuer="https://idp.example.test/realms/other")

    assert await other.load(request(value)) is None


async def test_a_session_sealed_with_another_secret_is_no_session(clock: Clock) -> None:
    value = await saved(sessions(clock), a_session(clock))

    assert await sessions(clock, secret="t" * 32).load(request(value)) is None


async def test_a_sealed_value_of_another_shape_is_no_session(clock: Clock) -> None:
    seal = Seal(SECRET)
    for content in (
        {},
        {**a_session(clock), "groups": "staff"},
        {k: v for k, v in a_session(clock).items() if k != "refresh"},
    ):
        value = seal.seal("session", content)
        assert await sessions(clock).load(request(value)) is None
    login = seal.seal("login", a_session(clock))
    assert await sessions(clock).load(request(login)) is None


async def test_a_session_too_large_is_saved_without_its_refresh_token(
    clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    store = sessions(clock)
    refresh = secrets.token_urlsafe(4000)

    value = await saved(store, a_session(clock, refresh=refresh))

    assert len(value) <= MAX_COOKIE
    assert "does not fit a cookie with its refresh token" in caplog.text
    loaded = await store.load(request(value))
    assert loaded is not None
    assert loaded["refresh"] is None


async def test_a_session_too_large_even_so_is_not_saved(clock: Clock) -> None:
    groups = [secrets.token_urlsafe(8) for _ in range(500)]

    with pytest.raises(ValueError, match="does not fit a cookie"):
        await sessions(clock).save(request(), a_session(clock, groups=groups))
