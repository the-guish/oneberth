# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""A refusal, the checks on a request, and where a sign-in may return."""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MAX_RETURN_TO = 2048
DEFAULT_RETURN_TO = "/"


class Refusal(Exception):
    """An answer in place of the handler's: ``{"error": …, "detail": …}``."""

    def __init__(
        self,
        status: int,
        error: str,
        detail: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.error = error
        self.detail = detail
        self.headers = dict(headers or {})

    def response(self) -> JSONResponse:
        body = {"error": self.error, "detail": self.detail}
        return JSONResponse(body, self.status, headers=self.headers)


def bearer_of(authorization: str | None) -> str | None:
    """The secret of an ``Authorization: Bearer`` header; ``None`` for anything else."""
    if authorization is None:
        return None
    scheme, _, secret = authorization.strip().partition(" ")
    secret = secret.strip()
    if scheme.lower() != "bearer" or not secret:
        return None
    return secret


def check_request(
    method: str,
    *,
    host: str | None,
    origin: str | None,
    fetch_site: str | None,
    bearer: bool,
    cookie: bool,
    local: bool,
    public_url: str,
) -> Refusal | None:
    """The refusal a request earns before it is routed, or ``None``.

    A browser sends the session cookie by itself, so a write with the cookie
    proves where it comes from: its ``Origin`` is the application's own. A
    bearer is never sent by a browser of its own accord, and needs no proof.

    Local mode has no credential at all, so any page in the browser could write
    to it: a request that names another origin, or another host, is refused.
    """
    if bearer and cookie:
        return Refusal(400, "TwoCredentials", "send a bearer or the session cookie")
    if local and (host or "").lower() != urlsplit(public_url).netloc:
        return Refusal(403, "WrongHost", f"local mode serves {public_url} alone")
    if method.upper() in SAFE_METHODS or not (cookie or local):
        return None
    named = (origin or "").strip().lower()
    site = (fetch_site or "").strip().lower()
    by_a_program = local and not named and not site  # curl, a test, a script
    if not by_a_program and (named != public_url or site not in ("", "same-origin")):
        return Refusal(
            403,
            "CrossOrigin",
            f"a write comes from {public_url}, not {named or 'an unnamed origin'}",
        )
    return None


def cookie_names(public_url: str) -> tuple[str, str, bool]:
    """The names of the session cookie and of the sign-in cookie, and whether
    they are ``Secure``.

    On ``https`` they start with ``__Host-Http-``. A loopback origin over
    ``http`` drops the prefix and ``Secure``, and ends the names with the port:
    browsers share cookies across the ports of one host.
    """
    parts = urlsplit(public_url)
    if parts.scheme == "http":
        port = parts.port or 80
        return f"oneberth_access_{port}", f"oneberth_access_login_{port}", False
    return "__Host-Http-oneberth_access", "__Host-Http-oneberth_access_login", True


def safe_return_to(value: object) -> str:
    """Where a sign-in may send the browser back: a path of this origin.

    Anything else, a URL of another site included, returns to ``/``.
    """
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_RETURN_TO
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or not value.isprintable()
        or any(c.isspace() for c in value)
    ):
        return DEFAULT_RETURN_TO
    return value
