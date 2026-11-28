# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The check of a bearer access token, against the keys its issuer publishes."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpx2
import jwt

from oneberth_access._config import Provider

log = logging.getLogger("oneberth_access")

ALGORITHMS = (
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
)
"""Asymmetric algorithms alone: never ``none``, never a shared secret."""

LEEWAY = 30
"""Seconds of clock difference allowed on ``exp``, ``nbf`` and ``iat``."""
KEYS_SECONDS = 300.0
"""How long the keys are trusted without asking the provider again."""
COOLDOWN_SECONDS = 30.0
"""After a fetch, an unknown key ID causes no new fetch for this long."""
RETRY_SECONDS = 10.0
"""After the provider fails, it is not asked again for this long."""
TIMEOUT_SECONDS = 5.0
"""The whole of a fetch: the discovery and the keys."""
MAX_BYTES = 1_000_000

# The first match names the refusal. The text never quotes the token.
_REFUSALS: tuple[tuple[type[jwt.PyJWTError], str], ...] = (
    (jwt.ExpiredSignatureError, "token has expired"),
    (jwt.ImmatureSignatureError, "token is not valid yet"),
    (jwt.InvalidAudienceError, "token is for another audience"),
    (jwt.InvalidIssuerError, "token is from another issuer"),
    (jwt.InvalidSignatureError, "signature does not verify"),
    (jwt.InvalidAlgorithmError, "signing algorithm is not allowed"),
    (jwt.InvalidKeyError, "signing key is too weak"),
    (jwt.DecodeError, "token is malformed"),
)


class TokenRefused(Exception):
    """The token proves nothing. The message is one of a fixed list, safe to show."""


class ProviderUnavailable(Exception):
    """The provider's keys are out of reach, so the token cannot be judged now."""


class Keys:
    """The signing keys of one provider, by key ID.

    A token whose key is in hand never waits for the provider. One request at a
    time asks the provider, and a whole fetch has one deadline.
    """

    def __init__(
        self, provider: Provider, transport: httpx2.AsyncBaseTransport | None
    ) -> None:
        self._provider = provider
        self._transport = transport
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at = -math.inf
        self._failed_at = -math.inf
        self._lock: asyncio.Lock | None = None
        self._jwks_uri: str | None = None

    def _cached(self, kid: str) -> jwt.PyJWK | None:
        fresh = time.monotonic() - self._fetched_at < KEYS_SECONDS
        return self._keys.get(kid) if fresh else None

    async def get(self, kid: str) -> jwt.PyJWK:
        if key := self._cached(kid):
            return key
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if key := self._cached(kid):  # fetched while this request waited
                return key
            now = time.monotonic()
            if now - self._failed_at < RETRY_SECONDS:
                raise ProviderUnavailable("the provider failed a moment ago")
            if now - self._fetched_at >= COOLDOWN_SECONDS:
                try:
                    async with asyncio.timeout(TIMEOUT_SECONDS):
                        await self._fetch()
                except (httpx2.HTTPError, TimeoutError, ValueError) as error:
                    self._failed_at = time.monotonic()
                    self._jwks_uri = None  # the next attempt reads the discovery again
                    log.warning("issuer %s: %r", self._provider.issuer, error)
                    raise ProviderUnavailable(str(error)) from error
        if key := self._cached(kid):
            return key
        raise TokenRefused("signing key is unknown")

    async def _fetch(self) -> None:
        async with httpx2.AsyncClient(transport=self._transport) as http:
            if self._jwks_uri is None:
                metadata = await _json(http, self._provider.metadata_url)
                uri = metadata.get("jwks_uri")
                if metadata.get("issuer") != self._provider.issuer:
                    raise ValueError(
                        f"the discovery names issuer {metadata.get('issuer')!r}"
                    )
                # An https issuer never gets its keys over less.
                if not isinstance(uri, str) or urlsplit(uri).scheme not in (
                    "https",
                    urlsplit(self._provider.issuer).scheme,
                ):
                    raise ValueError(f"the discovery names jwks_uri {uri!r}")
                self._jwks_uri = uri
            document = await _json(http, self._jwks_uri)
        try:
            listed = jwt.PyJWKSet.from_dict(document).keys
        except jwt.PyJWTError as error:
            raise ValueError(f"no usable key at {self._jwks_uri}: {error}") from error
        keys = {
            key.key_id: key
            for key in listed
            if key.key_id and key.public_key_use in ("sig", None)
        }
        if not keys:
            raise ValueError(f"no signing key at {self._jwks_uri}")
        self._keys, self._fetched_at = keys, time.monotonic()


async def _json(http: httpx2.AsyncClient, url: str) -> dict[str, Any]:
    """A JSON object from the provider: no redirect, and no more than a megabyte."""
    body = bytearray()
    async with http.stream("GET", url, follow_redirects=False) as answer:
        if answer.status_code != 200:
            raise ValueError(f"{url} answered {answer.status_code}")
        async for chunk in answer.aiter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise ValueError(f"{url} answered too much")
    document = json.loads(body)
    if not isinstance(document, dict):
        raise ValueError(f"{url} answered no JSON object")
    return document


class Bearers:
    """Verifies the access tokens of the providers that name an audience."""

    def __init__(
        self,
        providers: Iterable[Provider],
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._by_issuer = {
            p.issuer: (p, Keys(p, transport)) for p in providers if p.audience
        }

    async def verify(self, token: str) -> tuple[Provider, dict[str, Any]]:
        """The provider and the claims of a valid token, or ``TokenRefused``, or
        ``ProviderUnavailable``."""
        try:
            header = jwt.get_unverified_header(token)
            unverified = jwt.decode(token, options={"verify_signature": False})
        except (jwt.PyJWTError, ValueError):  # ValueError: text that is no UTF-8
            raise TokenRefused("token is malformed") from None
        # Checked before any request to the provider, which junk must not cause.
        if header.get("alg") not in ALGORITHMS:
            raise TokenRefused("signing algorithm is not allowed")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise TokenRefused("token names no signing key")
        issuer = unverified.get("iss")
        found = self._by_issuer.get(issuer) if isinstance(issuer, str) else None
        if found is None:
            raise TokenRefused("token is from another issuer")
        provider, keys = found
        key = await keys.get(kid)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=list(ALGORITHMS),
                audience=provider.audience,
                issuer=provider.issuer,
                leeway=LEEWAY,
                options={
                    "require": ["exp", "iss", "aud", "sub"],
                    "enforce_minimum_key_length": True,
                },
            )
        except jwt.PyJWTError as error:
            log.debug("token refused: %r", error)
            if isinstance(error, jwt.MissingRequiredClaimError):
                raise TokenRefused(f"token has no {error.claim} claim") from None
            reasons = (text for kind, text in _REFUSALS if isinstance(error, kind))
            raise TokenRefused(next(reasons, "token is invalid")) from None
        if not isinstance(claims["sub"], str) or not claims["sub"]:
            raise TokenRefused("token has no sub claim")
        return provider, claims
