# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""A stand-in OpenID Connect provider, for an application's tests.

It answers over an ``httpx2`` transport: discovery, the JWKS, the token
endpoint for codes, refresh tokens and client credentials, and revocation. Its
tokens are real JWTs, signed with an RSA key it generates::

    idp = StandInProvider()
    access = Access(idp.config(PUBLIC_URL, policy), transport=idp.transport)
    access.install(app)
    client = TestClient(app, base_url=PUBLIC_URL)
    sign_in(client, idp, groups=["orders-editors"])
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from starlette.testclient import TestClient

from oneberth_access._config import Config, Provider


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
        self.down = False
        """Whether the provider is out of reach."""
        self.refresh_tokens = True
        """Whether a sign-in gets a refresh token."""
        self.refresh_token_bytes = 24
        """How long a refresh token is. Some providers' are a JWT of a kilobyte."""
        self.transport = httpx2.MockTransport(self.handle)
        self._codes: dict[str, tuple[str, str, dict[str, Any]]] = {}
        self._sessions: dict[str, dict[str, Any]] = {}

    def config(self, public_url: str, policy: Path, **settings: Any) -> Config:
        return Config(
            public_url=public_url,
            policy=policy,
            providers=(self.provider,),
            session_secret=secrets.token_urlsafe(32),
            **settings,
        )

    def sign(self, claims: Mapping[str, Any], **headers: Any) -> str:
        """A JWT of ``claims``, signed with the provider's key."""
        return jwt.encode(
            dict(claims), self.key, "RS256", headers={"kid": self.kid, **headers}
        )

    def access_token(self, subject: str, *, lifetime: int = 300, **claims: Any) -> str:
        """An access token for the application's audience, as the provider
        issues it to a service or to a person's device."""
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
        person = {"sub": "person-1", "nonce": query["nonce"], **claims}
        self._codes[code] = (query["code_challenge"], query["redirect_uri"], person)
        state = urlencode({"code": code, "state": query["state"]})
        return f"{query['redirect_uri']}?{state}"

    def change(self, subject: str, **claims: Any) -> None:
        """The provider changes what it says of a person: their groups, their name."""
        for person in self._sessions.values():
            if person["sub"] == subject:
                person.update(claims)

    def end_sessions(self, subject: str) -> None:
        """The provider ends a person's sessions: disabled, or signed out there."""
        self._sessions = {
            token: person
            for token, person in self._sessions.items()
            if person["sub"] != subject
        }

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.requests.append(f"{request.method} {path}")
        if self.down:
            raise httpx2.ConnectError("the provider is out of reach", request=request)
        base = urlsplit(self.issuer).path.rstrip("/")
        if path == f"{base}/.well-known/openid-configuration":
            return httpx2.Response(200, json=self.metadata())
        if path == f"{base}/jwks":
            key = RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
            key.update(kid=self.kid, use="sig", alg="RS256")
            return httpx2.Response(200, json={"keys": [key]})
        if path == f"{base}/token" and request.method == "POST":
            return self._token(request)
        if path == f"{base}/revoke" and request.method == "POST":
            form = _form(request)
            if _client_of(request, form) != self._client:
                return httpx2.Response(401, json={"error": "invalid_client"})
            self._sessions.pop(form.get("token", ""), None)
            return httpx2.Response(200)
        return httpx2.Response(404, json={"error": "not_found"})

    def metadata(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "revocation_endpoint": f"{self.issuer}/revoke",
            "jwks_uri": f"{self.issuer}/jwks",
            "response_types_supported": ["code"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
        }

    @property
    def _client(self) -> tuple[str, str]:
        return self.provider.client_id, self.provider.client_secret

    def _token(self, request: httpx2.Request) -> httpx2.Response:
        form = _form(request)
        client_id, secret = _client_of(request, form)
        grant = form.get("grant_type")
        if grant == "client_credentials":
            service = self.services.get(client_id)
            if service is None or service[0] != secret:
                return httpx2.Response(401, json={"error": "invalid_client"})
            token = self.access_token(client_id, cid=client_id, **service[1])
            return httpx2.Response(200, json=_bearer(token))
        if (client_id, secret) != self._client:
            return httpx2.Response(401, json={"error": "invalid_client"})
        if grant == "refresh_token":
            # A refresh token is used once: the answer carries the next one.
            person = self._sessions.pop(form.get("refresh_token", ""), None)
            if person is None:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            return self._tokens(person)
        found = self._codes.pop(form.get("code", ""), None)
        if found is None or grant != "authorization_code":
            return httpx2.Response(400, json={"error": "invalid_grant"})
        challenge, redirect_uri, person = found
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        verifier = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        if verifier != challenge or form.get("redirect_uri") != redirect_uri:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        return self._tokens(person)

    def _tokens(self, person: dict[str, Any]) -> httpx2.Response:
        now = int(time.time())
        answer = _bearer(self.access_token(person["sub"]))
        answer["id_token"] = self.sign(
            {
                "iss": self.issuer,
                "aud": self.provider.client_id,
                "iat": now,
                "exp": now + 300,
                **person,
            }
        )
        if self.refresh_tokens:
            answer["refresh_token"] = secrets.token_urlsafe(self.refresh_token_bytes)
            # The nonce belongs to the sign-in, not to the tokens after it.
            kept = {k: v for k, v in person.items() if k != "nonce"}
            self._sessions[answer["refresh_token"]] = kept
        return httpx2.Response(200, json=answer)


def sign_in(
    client: TestClient,
    idp: StandInProvider,
    *,
    return_to: str | None = None,
    **claims: Any,
) -> httpx2.Response:
    """Sign a person in through the stand-in, as a browser would: the login
    route, the provider's page, the callback. The client holds the session
    cookie afterwards. Returns the callback's answer."""
    params = {} if return_to is None else {"return_to": return_to}
    login = client.get(
        f"/auth/login/{idp.provider.id}", params=params, follow_redirects=False
    )
    assert login.status_code == 302, login.text
    callback = idp.authorize(login.headers["location"], **claims)
    return client.get(callback, follow_redirects=False)


def _form(request: httpx2.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def _client_of(request: httpx2.Request, form: dict[str, str]) -> tuple[str, str]:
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
