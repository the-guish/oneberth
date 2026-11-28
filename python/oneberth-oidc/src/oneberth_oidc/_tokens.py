# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The check of a bearer access token, on PyJWT and the provider's JWKS."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import httpx
import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError

from oneberth_oidc._config import Provider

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
"""Seconds of clock skew allowed on ``exp``, ``nbf`` and ``iat``."""

KEYS_LIFESPAN = 300
"""Seconds the JWKS is cached. An unknown ``kid`` fetches it again."""

TIMEOUT = 10


class TokenError(Exception):
    """A bearer token that proves nothing."""


class _Keys(PyJWKClient):
    """PyJWKClient's caches, fetching over ``httpx``: the issuer's discovery
    first, then the JWKS it names. A test hands it a stand-in transport."""

    def __init__(self, provider: Provider, transport: httpx.BaseTransport | None):
        super().__init__(provider.metadata_url, lifespan=KEYS_LIFESPAN)
        self._issuer = provider.issuer
        self._transport = transport
        self._jwks_uri: str | None = None

    def fetch_data(self) -> Any:
        try:
            with httpx.Client(transport=self._transport, timeout=TIMEOUT) as client:
                if self._jwks_uri is None:
                    answer = client.get(self.uri)
                    answer.raise_for_status()
                    metadata = answer.json()
                    if metadata.get("issuer") != self._issuer:
                        raise PyJWKClientError("the discovery names another issuer")
                    if not isinstance(metadata.get("jwks_uri"), str):
                        raise PyJWKClientError("the discovery names no jwks_uri")
                    self._jwks_uri = metadata["jwks_uri"]
                answer = client.get(self._jwks_uri)
                answer.raise_for_status()
                return answer.json()
        except (httpx.HTTPError, ValueError) as error:
            raise PyJWKClientConnectionError(f"no keys from {self.uri}") from error


class Bearers:
    """Verifies the access tokens of the providers that name an audience."""

    def __init__(
        self, providers: Iterable[Provider], transport: httpx.BaseTransport | None
    ) -> None:
        self._by_issuer = {
            p.issuer: (p, _Keys(p, transport)) for p in providers if p.audience
        }

    def verify(self, token: str) -> tuple[Provider, dict[str, Any]]:
        """The provider and the claims of a valid token. Blocking: the JWKS
        may be fetched."""
        try:
            header = jwt.get_unverified_header(token)
            unverified = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError as error:
            raise TokenError("the bearer is not a JWT") from error
        if header.get("alg") not in ALGORITHMS:
            raise TokenError("the bearer's algorithm is not an asymmetric one")
        found = self._by_issuer.get(str(unverified.get("iss")))
        if found is None:
            raise TokenError("no provider here issues the bearer")
        provider, keys = found
        try:
            key = keys.get_signing_key_from_jwt(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key,
                algorithms=list(ALGORITHMS),
                audience=provider.audience,
                issuer=provider.issuer,
                leeway=LEEWAY,
                options={"require": ["exp", "iat", "iss", "sub", "aud"]},
            )
        except jwt.PyJWTError as error:
            raise TokenError(f"the bearer is refused: {error}") from error
        return provider, claims
