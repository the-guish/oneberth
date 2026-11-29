# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The sealed cookies, and the middleware that checks a request and sets them.

A cookie is encrypted and signed with Fernet, from the `cryptography` package.
The browser holds the sealed cookie, and cannot read it.
"""

from __future__ import annotations

import base64
import json
import zlib
from typing import TYPE_CHECKING, Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from oneberth_access._checks import (
    Refusal,
    bearer_of,
    check_request,
    cookie_names,
)

if TYPE_CHECKING:
    from oneberth_access._access import Access

ACCESS_KEY = "oneberth_access.access"
"""Where the middleware puts the ``Access`` in the scope."""
PENDING_KEY = "oneberth_access.cookies"
"""Where a handler leaves the cookies to set: name to (value, seconds, SameSite)."""
MAX_COOKIE = 4000
"""A browser drops a cookie over 4096 bytes, name and attributes included."""

Pending = dict[str, tuple[str, int, str]]


class Seal:
    """Seals a JSON object into a cookie's value, and opens it again."""

    def __init__(self, secret: str) -> None:
        key = HKDF(hashes.SHA256(), 32, None, b"oneberth-access cookies").derive(
            secret.encode()
        )
        self._fernet = Fernet(base64.urlsafe_b64encode(key))

    def seal(self, kind: str, content: dict[str, Any]) -> str:
        packed = zlib.compress(
            json.dumps([kind, content], separators=(",", ":")).encode()
        )
        return self._fernet.encrypt(packed).decode()

    def open(
        self, kind: str, value: str | None, seconds: float
    ) -> dict[str, Any] | None:
        """The content of a cookie of this kind, sealed here and not older than
        ``seconds``; ``None`` for anything else."""
        if not value:
            return None
        try:
            packed = self._fernet.decrypt(value.encode(), ttl=max(int(seconds), 1))
            found, content = json.loads(zlib.decompress(packed))
        except (InvalidToken, ValueError, zlib.error):
            return None
        return content if found == kind and isinstance(content, dict) else None


class AccessMiddleware:
    """Plain ASGI: the checks on every request before routing. On the answer,
    the cookies a handler asked for and who may frame it.

    A request with an ``Authorization: Bearer`` header is another application's
    call.
    The call proves its caller before routing, and its cookies are not read.
    """

    def __init__(self, app: ASGIApp, *, access: Access) -> None:
        self.app = app
        self.access = access
        self.session, self.login, self.secure = cookie_names(access.config.public_url)
        shell = access.config.shell
        self.framing = "frame-ancestors " + (shell or "'none'")
        """Who may show the application in a frame: the shell alone, or nobody."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        call = bearer_of(headers.get("authorization")) is not None
        refusal = check_request(
            scope["method"],
            origin=headers.get("origin"),
            fetch_site=headers.get("sec-fetch-site"),
            cookie=not call and self.session in HTTPConnection(scope).cookies,
            public_url=self.access.config.public_url,
        )
        if call and await self.access.principal_of(Request(scope)) is None:
            refusal = Refusal(
                401, "Unauthenticated", "the call proves no calling application"
            )
        pending: Pending = {}

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                answer = MutableHeaders(scope=message)
                # A header of its own: the application's own policy applies
                # beside it.
                answer.append("content-security-policy", self.framing)
                for name, (value, seconds, same_site) in pending.items():
                    answer.append(
                        "set-cookie", self._cookie(name, value, seconds, same_site)
                    )
            await send(message)

        if refusal is not None:
            await refusal.response()(scope, receive, send_with_headers)
            return
        scope[ACCESS_KEY] = self.access
        scope[PENDING_KEY] = pending
        await self.app(scope, receive, send_with_headers)

    def _cookie(self, name: str, value: str, seconds: int, same_site: str) -> str:
        parts = [f"{name}={value}", "Path=/", "HttpOnly", f"SameSite={same_site}"]
        parts.append(f"Max-Age={seconds if value else 0}")
        if self.secure:
            parts.append("Secure")
        return "; ".join(parts)
