# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Where a session is kept: the seam of three operations, and the sealed cookie.

``Access`` reads and writes a session through ``load``, ``save`` and ``end``
alone. ``CookieSessions`` keeps the session in a sealed cookie of the browser.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from starlette.requests import Request

from oneberth_access._cookies import MAX_COOKIE, PENDING_KEY, Seal

log = logging.getLogger("oneberth_access")

Session = dict[str, Any]
"""``claims``: what the session keeps of the ID token. ``groups``: the groups
of the ID token that the roles file names. ``refresh``: the refresh token, or
``None``. ``checked``: when the identity provider last confirmed the session.
``end``: when the session ends, whatever the identity provider says."""

_KIND = "session"
_SAME_SITE = "Strict"


class Sessions(Protocol):
    """Where the session of a request is kept."""

    async def load(self, request: Request) -> Session | None:
        """The session of the request; ``None`` for none, or one that is over."""
        ...

    async def save(self, request: Request, session: Session) -> None:
        """Keep the session for the next requests of the browser."""
        ...

    async def end(self, request: Request) -> None:
        """End the session of the request."""
        ...


class CookieSessions:
    """The session in a sealed cookie: the browser holds it, and cannot read it.

    The answer carries the cookie through the middleware's pending cookies.
    """

    def __init__(
        self,
        seal: Seal,
        *,
        cookie: str,
        issuer: str,
        session_hours: float,
        clock: Callable[[], float],
    ) -> None:
        self._seal = seal
        self._cookie = cookie
        self._issuer = issuer
        self._seconds = session_hours * 3600
        self._clock = clock

    async def load(self, request: Request) -> Session | None:
        value = request.cookies.get(self._cookie)
        session = self._seal.open(_KIND, value, self._seconds)
        if session is None or not _well_formed(session):
            return None
        if session["end"] <= self._clock():
            return None
        if session["claims"]["iss"] != self._issuer:
            return None  # an identity provider the configuration no longer names
        return session

    async def save(self, request: Request, session: Session) -> None:
        value = self._seal.seal(_KIND, session)
        if len(value) > MAX_COOKIE and session["refresh"]:
            log.warning(
                "the session of %s does not fit a cookie with its refresh token: "
                "it is kept without one, and is not checked with the identity "
                "provider",
                session["claims"]["sub"],
            )
            value = self._seal.seal(_KIND, {**session, "refresh": None})
        if len(value) > MAX_COOKIE:
            raise ValueError("the session does not fit a cookie")
        seconds = max(int(session["end"] - self._clock()), 1)
        request.scope[PENDING_KEY][self._cookie] = (value, seconds, _SAME_SITE)

    async def end(self, request: Request) -> None:
        request.scope[PENDING_KEY][self._cookie] = ("", 0, _SAME_SITE)


def _well_formed(session: Session) -> bool:
    """Whether a sealed session has the shape this version writes."""
    claims = session.get("claims")
    groups = session.get("groups")
    return (
        isinstance(claims, dict)
        and isinstance(claims.get("iss"), str)
        and isinstance(claims.get("sub"), str)
        and isinstance(groups, list)
        and all(isinstance(group, str) for group in groups)
        and isinstance(session.get("refresh", False), str | None)
        and isinstance(session.get("checked"), int | float)
        and isinstance(session.get("end"), int | float)
    )
