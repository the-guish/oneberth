# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""A stand-in OpenID Connect provider, for an application's tests.

It answers over an ``httpx`` transport: discovery, the JWKS, the token
endpoint for codes and for client credentials. Its tokens are real JWTs,
signed with an RSA key it generates. ``authorize`` plays the person at the
provider's sign-in page::

    provider = StandInProvider()
    auth = Auth(provider.config(public_url), roles, transport=provider.transport)
    login = client.get("/auth/login/idp", follow_redirects=False)
    client.get(provider.authorize(login.headers["location"], groups=["app/user"]))
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from oneberth_oidc._config import Config, Provider


class StandInProvider:
    """One issuer, one client of the application, and services by client id."""

    def __init__(
        self,
        issuer: str = "https://idp.example.test/realms/test",
        *,
        id: str = "idp",
        client_id: str = "app",
        client_secret: str = "app secret:1",
        audience: str = "api://app",
        roles_claim: tuple[str, ...] = ("groups",),
    ) -> None:
        self.issuer = issuer
        self.provider = Provider(
            id=id,
            issuer=issuer,
            client_id=client_id,
            client_secret=client_secret,
            audience=audience,
            roles_claim=roles_claim,
            title="Stand-in",
        )
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = secrets.token_hex(4)
        self.services: dict[str, tuple[str, dict[str, Any]]] = {}
        self.requests: list[str] = []
        self.transport = httpx.MockTransport(self.handle)
        self._codes: dict[str, tuple[str, str, dict[str, Any]]] = {}

    def config(self, public_url: str, *, session_hours: float = 12) -> Config:
        return Config(
            public_url=public_url,
            session_secret=secrets.token_urlsafe(32),
            providers=(self.provider,),
            session_hours=session_hours,
        )

    def sign(self, claims: Mapping[str, Any], **headers: Any) -> str:
        """A JWT of ``claims``, signed with the provider's key."""
        return jwt.encode(
            dict(claims), self.key, "RS256", headers={"kid": self.kid, **headers}
        )

    def access_token(self, subject: str, *, lifetime: int = 300, **claims: Any) -> str:
        """An access token for the application's audience, as the provider
        issues it to a person's device or to a service."""
        now = int(time.time())
        return self.sign(
            {
                "iss": self.issuer,
                "sub": subject,
                "aud": self.provider.audience,
                "iat": now,
                "nbf": now,
                "exp": now + lifetime,
                **claims,
            }
        )

    def add_service(self, client_id: str, secret: str, **claims: Any) -> None:
        """A client that may use the client credentials grant."""
        self.services[client_id] = (secret, claims)

    def authorize(self, url: str, **claims: Any) -> str:
        """The person signs in at ``url``; the callback URL the browser follows."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert query["response_type"] == "code"
        assert query["code_challenge_method"] == "S256"
        assert query["client_id"] == self.provider.client_id
        assert "openid" in query["scope"].split()
        code = secrets.token_urlsafe(8)
        now = int(time.time())
        id_token = {
            "iss": self.issuer,
            "aud": self.provider.client_id,
            "sub": "person-1",
            "iat": now,
            "exp": now + 300,
            "nonce": query["nonce"],
            **claims,
        }
        self._codes[code] = (query["code_challenge"], query["redirect_uri"], id_token)
        state = urlencode({"code": code, "state": query["state"]})
        return f"{query['redirect_uri']}?{state}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(f"{request.method} {path}")
        base = urlsplit(self.issuer).path.rstrip("/")
        if path == f"{base}/.well-known/openid-configuration":
            return httpx.Response(200, json=self.metadata())
        if path == f"{base}/jwks":
            key = RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
            key.update(kid=self.kid, use="sig", alg="RS256")
            return httpx.Response(200, json={"keys": [key]})
        if path == f"{base}/token" and request.method == "POST":
            return self._token(request)
        return httpx.Response(404, json={"error": "not_found"})

    def metadata(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "jwks_uri": f"{self.issuer}/jwks",
            "response_types_supported": ["code"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
        }

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        client_id, secret = _client_of(request, form)
        if form.get("grant_type") == "client_credentials":
            service = self.services.get(client_id)
            if service is None or service[0] != secret:
                return httpx.Response(401, json={"error": "invalid_client"})
            token = self.access_token(client_id, cid=client_id, **service[1])
            return httpx.Response(200, json=_bearer(token))
        if (client_id, secret) != (
            self.provider.client_id,
            self.provider.client_secret,
        ):
            return httpx.Response(401, json={"error": "invalid_client"})
        found = self._codes.pop(form.get("code", ""), None)
        if found is None or form.get("grant_type") != "authorization_code":
            return httpx.Response(400, json={"error": "invalid_grant"})
        challenge, redirect_uri, claims = found
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        verifier = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        if verifier != challenge or form.get("redirect_uri") != redirect_uri:
            return httpx.Response(400, json={"error": "invalid_grant"})
        answer = _bearer(self.access_token(claims["sub"]))
        answer["id_token"] = self.sign(claims)
        return httpx.Response(200, json=answer)


def _client_of(request: httpx.Request, form: dict[str, str]) -> tuple[str, str]:
    """The client's id and secret: HTTP Basic, or in the form."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "basic":
        pair = base64.b64decode(value).decode()
        # RFC 6749 2.3.1: each half form-encoded before they are joined.
        client_id, _, secret = pair.partition(":")
        return unquote(client_id.replace("+", " ")), unquote(secret.replace("+", " "))
    return form.get("client_id", ""), form.get("client_secret", "")


def _bearer(token: str) -> dict[str, Any]:
    return {"access_token": token, "token_type": "Bearer", "expires_in": 300}
