# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The checks on a request, the session cookie, and where a sign-in may return.

Ported from ``oneberth.web._checks``. ``RequestChecks`` runs them before
routing, so a refused write never reaches a handler.
"""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_OTHER_SITES = frozenset({"cross-site", "same-site"})
MAX_RETURN_TO = 2048
DEFAULT_RETURN_TO = "/"


class Refusal(Exception):
    """An answer before the handler runs: ``{"error": …, "detail": …}``."""

    def __init__(self, status: int, error: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.error = error
        self.detail = detail

    def response(self) -> JSONResponse:
        headers = {"www-authenticate": "Bearer"} if self.status == 401 else None
        body = {"error": self.error, "detail": self.detail}
        return JSONResponse(body, self.status, headers=headers)


def bearer_of(authorization: str | None) -> str | None:
    """The secret of an ``Authorization: Bearer`` header; ``None`` for anything else."""
    if authorization is None:
        return None
    scheme, _, secret = authorization.strip().partition(" ")
    secret = secret.strip()
    if scheme.lower() != "bearer" or not secret:
        return None
    return secret


def media_type(content_type: str | None) -> str:
    return (content_type or "").partition(";")[0].strip().lower()


def check_request(
    method: str,
    *,
    content_type: str | None,
    has_body: bool,
    fetch_site: str | None,
    origin: str | None,
    bearer: bool,
    cookie: bool,
    public_url: str,
) -> Refusal | None:
    """The refusal a request earns before it is routed, or ``None``."""
    if bearer and cookie:
        return Refusal(400, "TwoCredentials", "send a bearer or the session cookie")
    if method.upper() in SAFE_METHODS:
        return None
    if (fetch_site or "").strip().lower() in _OTHER_SITES:
        return Refusal(403, "CrossSite", "a write from a page on another site")
    # A DELETE without a body names what it removes in its path. A page on
    # another site cannot send one without a preflight, which nothing answers.
    exempt = method.upper() == "DELETE" and not has_body
    if not exempt and media_type(content_type) != "application/json":
        return Refusal(415, "UnsupportedMediaType", "a write is application/json")
    if cookie and not bearer and (origin or "").strip().lower() != public_url:
        return Refusal(
            403,
            "CrossOrigin",
            f"a write with the session cookie comes from {public_url}, not "
            f"{origin or 'an unnamed origin'}",
        )
    return None


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def session_cookie(public_url: str) -> tuple[str, bool]:
    """The session cookie's name, and whether it is ``Secure``.

    On ``https`` it is ``__Host-`` prefixed and ``Secure``. A loopback origin
    over ``http`` drops both and ends the name with the port: browsers share
    cookies across the ports of one host.
    """
    parts = urlsplit(public_url)
    if parts.scheme == "http" and is_loopback(parts.hostname or ""):
        return f"oneberth_session_{parts.port or 80}", False
    return "__Host-oneberth_session", True


def safe_return_to(value: str | None) -> str:
    """Where a sign-in may send the browser back: a path of this origin.

    Anything else, a URL of another site included, returns to ``/``.
    """
    if (
        not value
        or len(value) > MAX_RETURN_TO
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or not value.isprintable()
        or any(c.isspace() for c in value)
    ):
        return DEFAULT_RETURN_TO
    return value


class RequestChecks:
    """Plain ASGI: the checks on every request, before routing.

    It also puts ``context`` in the scope under ``key``, for ``require``.
    """

    def __init__(
        self, app: ASGIApp, *, public_url: str, cookie: str, key: str, context: Any
    ) -> None:
        self.app = app
        self.public_url = public_url
        self.cookie = cookie
        self.key = key
        self.context = context

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        scope[self.key] = self.context
        headers = Headers(scope=scope)
        length = headers.get("content-length")
        refusal = check_request(
            scope["method"],
            content_type=headers.get("content-type"),
            has_body=(length not in (None, "0")) or "transfer-encoding" in headers,
            fetch_site=headers.get("sec-fetch-site"),
            origin=headers.get("origin"),
            bearer=bearer_of(headers.get("authorization")) is not None,
            cookie=self.cookie in HTTPConnection(scope).cookies,
            public_url=self.public_url,
        )
        if refusal is not None:
            await refusal.response()(scope, receive, send)
            return
        await self.app(scope, receive, send)
