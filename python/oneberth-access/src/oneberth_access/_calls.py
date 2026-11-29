# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The proof of a calling application: the seam on each side, and the fixed
secret behind it.

The called application asks ``Callers`` which application a credential proves.
``SecretCallers`` answers from the configured secrets. The calling application
proves itself with an ``httpx2.Auth``: ``SecretProof`` sends its secret. A
token of an identity provider would replace both, and the rest of a call stays.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Generator, Mapping
from typing import Protocol
from urllib.parse import urlsplit

import httpx2


class Callers(Protocol):
    """Which application a credential proves."""

    async def application_of(self, credential: str) -> str | None:
        """The name of the calling application; ``None`` for none."""
        ...


class SecretCallers:
    """Each calling application proves itself with a fixed secret of its own."""

    def __init__(self, callers: Mapping[str, str]) -> None:
        """``callers``: the name of each calling application, and its secret."""
        self._digests = [(name, _digest(secret)) for name, secret in callers.items()]

    async def application_of(self, credential: str) -> str | None:
        # Every secret is compared, in constant time, whichever matches.
        offered = _digest(credential)
        found = None
        for name, digest in self._digests:
            if hmac.compare_digest(offered, digest):
                found = name
        return found


class SecretProof(httpx2.Auth):
    """The calling side: the secret, as a bearer credential, on each request to
    the called application's origin alone."""

    def __init__(self, secret: str, origin: str) -> None:
        self._header = f"Bearer {secret}"
        self._origin = origin_of(origin)

    def auth_flow(
        self, request: httpx2.Request
    ) -> Generator[httpx2.Request, httpx2.Response, None]:
        if origin_of(str(request.url)) != self._origin:
            raise ValueError(
                f"a call to {self._origin} sends no request to {request.url.host}"
            )
        request.headers["Authorization"] = self._header
        yield request


def _digest(value: str) -> bytes:
    """A digest of one length, whatever the length of the value."""
    return hashlib.sha256(value.encode()).digest()


def origin_of(url: str) -> str:
    """The origin of a URL, without the default port of its scheme."""
    parts = urlsplit(url.lower())
    default = {"http": 80, "https": 443}.get(parts.scheme)
    port = "" if parts.port in (None, default) else f":{parts.port}"
    return f"{parts.scheme}://{parts.hostname}{port}"
