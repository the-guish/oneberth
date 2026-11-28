# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Who is asking, the dependency that checks a permission, and the /auth routes.

The browser signs in with the authorization code flow on Authlib, and the
session lives in Starlette's signed cookie. A worker, a CLI or a service sends
an access token of the provider as a bearer. Nothing is stored here.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import replace
from typing import Any

import httpx
import jwt
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, FastAPI, HTTPException, Request
from joserfc.errors import JoseError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, RedirectResponse, Response

from oneberth_oidc._checks import (
    Refusal,
    RequestChecks,
    bearer_of,
    safe_return_to,
    session_cookie,
)
from oneberth_oidc._config import Config, Provider
from oneberth_oidc._principal import Principal, kind_of
from oneberth_oidc._roles import RoleMap
from oneberth_oidc._tokens import ALGORITHMS, LEEWAY, Bearers, TokenError

AUTH_KEY = "oneberth_oidc.auth"
"""Where ``RequestChecks`` puts the ``Auth`` in the scope."""
_PRINCIPAL_KEY = "oneberth_oidc.principal"
_SESSION = "oneberth_oidc.session"
_RETURN_TO = "oneberth_oidc.return_to"
_KEPT_CLAIMS = ("iss", "sub", "name", "preferred_username", "email", "email_verified")
"""What the session cookie keeps of the ID token, besides the roles."""


class Auth:
    """Sign-in and roles for one application, against its providers."""

    def __init__(
        self,
        config: Config,
        roles: RoleMap | Mapping[str, Iterable[str]],
        *,
        transport: httpx.MockTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """``transport`` replaces the network, and ``clock`` the time of the
        session's end, for tests."""
        self.config = config
        self._clock = clock
        self.roles = roles if isinstance(roles, RoleMap) else RoleMap(roles)
        self.cookie, self._secure = session_cookie(config.public_url)
        self._oauth = OAuth()
        for p in config.providers:
            if not p.client_secret:
                continue
            client_kwargs: dict[str, Any] = {
                "scope": " ".join(p.scopes),
                "code_challenge_method": "S256",
            }
            if transport is not None:
                client_kwargs["transport"] = transport
            self._oauth.register(
                p.id,
                client_id=p.client_id,
                client_secret=p.client_secret,
                server_metadata_url=p.metadata_url,
                client_kwargs=client_kwargs,
            )
        self._bearers = Bearers(config.providers, transport)
        self.router = self._routes()

    def install(self, app: FastAPI) -> None:
        """Add the session, the checks on a request and the /auth routes."""
        app.add_middleware(
            SessionMiddleware,
            secret_key=self.config.session_secret,
            session_cookie=self.cookie,
            max_age=round(self.config.session_hours * 3600),
            same_site="lax",
            https_only=self._secure,
        )
        # Added last, so it runs first.
        app.add_middleware(
            RequestChecks,
            public_url=self.config.public_url,
            cookie=self.cookie,
            key=AUTH_KEY,
            context=self,
        )
        app.include_router(self.router)

    async def principal_of(self, connection: HTTPConnection) -> Principal | None:
        """Who is asking; ``None`` for nobody. ``Refusal`` for a request with
        both credentials, or with a bearer that proves nothing."""
        cached = connection.scope.get(_PRINCIPAL_KEY)
        if isinstance(cached, Principal):
            return cached
        token = bearer_of(connection.headers.get("authorization"))
        if token is not None and self.cookie in connection.cookies:
            raise Refusal(400, "TwoCredentials", "send a bearer or the session cookie")
        principal: Principal | None
        if token is not None:
            try:
                provider, claims = await run_in_threadpool(self._bearers.verify, token)
            except TokenError as error:
                raise Refusal(401, "Unauthenticated", str(error)) from error
            principal = Principal.of(claims, provider.roles_of(claims), kind_of(claims))
        else:
            principal = self._session_principal(connection)
        if principal is not None:
            connection.scope[_PRINCIPAL_KEY] = principal
        return principal

    def _session_principal(self, connection: HTTPConnection) -> Principal | None:
        if "session" not in connection.scope:
            return None
        kept = connection.session.get(_SESSION)
        # The cookie is signed again on each answer: the end is kept inside it.
        if not isinstance(kept, dict) or kept.get("until", 0) <= self._clock():
            return None
        roles = frozenset(kept.get("roles", ()))
        return Principal.of(kept["claims"], roles, "person")

    def _routes(self) -> APIRouter:
        router = APIRouter(prefix="/auth", tags=["auth"])

        @router.get("/session")
        async def session(request: Request) -> dict[str, Any]:
            try:
                principal = await self.principal_of(request)
            except Refusal:
                principal = None
            return {
                "principal": None if principal is None else _describe(principal),
                "providers": [
                    {
                        "id": p.id,
                        "title": p.title or p.id,
                        "login": f"/auth/login/{p.id}",
                    }
                    for p in self.config.providers
                    if p.client_secret
                ],
            }

        @router.get("/login/{provider}")
        async def login(
            provider: str, request: Request, return_to: str | None = None
        ) -> Response:
            client = self._client(provider)
            request.session[_RETURN_TO] = safe_return_to(return_to)
            answer: Response = await client.authorize_redirect(
                request, self._redirect_uri(provider)
            )
            return answer

        @router.get("/callback/{provider}")
        async def callback(provider: str, request: Request) -> Response:
            client = self._client(provider)
            found = self.config.provider(provider)
            assert found is not None
            try:
                token = await client.authorize_access_token(
                    request,
                    claims_options={"iss": {"essential": True, "value": found.issuer}},
                    leeway=LEEWAY,
                )
                claims = dict(token["userinfo"])
                if jwt.get_unverified_header(token["id_token"]).get("alg") not in (
                    ALGORITHMS
                ):
                    raise ValueError("the ID token's algorithm is not asymmetric")
            except (OAuthError, JoseError, jwt.PyJWTError, httpx.HTTPError) as error:
                return _refused(f"the sign-in failed: {error}")
            except (KeyError, TypeError, ValueError) as error:
                return _refused(f"the provider's answer is not a sign-in: {error}")
            return_to = safe_return_to(request.session.pop(_RETURN_TO, None))
            until = self._clock() + self.config.session_hours * 3600
            request.session[_SESSION] = _kept(found, claims, until)
            return RedirectResponse(return_to, status_code=303)

        @router.post("/logout", status_code=204)
        async def logout(request: Request) -> Response:
            request.session.pop(_SESSION, None)
            return Response(status_code=204)

        return router

    def _client(self, provider: str) -> Any:
        client = self._oauth.create_client(provider)
        if client is None:
            raise HTTPException(404, f"no provider {provider!r} signs people in here")
        return client

    def _redirect_uri(self, provider: str) -> str:
        # From the configuration, never the Host header.
        return f"{self.config.public_url}/auth/callback/{provider}"


def _kept(
    provider: Provider, claims: Mapping[str, Any], until: float
) -> dict[str, Any]:
    return {
        "claims": {k: claims[k] for k in _KEPT_CLAIMS if k in claims},
        "roles": sorted(provider.roles_of(claims)),
        "until": until,
    }


def _refused(detail: str) -> Response:
    return JSONResponse({"error": "SignInFailed", "detail": detail}, 400)


def _describe(principal: Principal) -> dict[str, Any]:
    return {
        "subject": principal.subject,
        "issuer": principal.issuer,
        "name": principal.name,
        "email": principal.email,
        "kind": principal.kind,
        "roles": sorted(principal.roles),
    }


def require(
    permission: str, resource_param: str | None = None, *, bound: bool = False
) -> Callable[[Request], Awaitable[Principal]]:
    """A FastAPI dependency: the principal, once it holds ``permission``.

    ``resource_param`` names the path parameter the permission applies to. A
    route without one refuses bound grants. With ``bound``, it accepts a bound
    grant and the principal's ``resource`` is that grant's resource.
    """

    async def dependency(request: Request) -> Principal:
        auth = request.scope.get(AUTH_KEY)
        if not isinstance(auth, Auth):
            raise RuntimeError("require needs Auth.install on the application")
        try:
            principal = await auth.principal_of(request)
        except Refusal as refusal:
            raise _http(refusal) from refusal
        if principal is None:
            raise _http(Refusal(401, "Unauthenticated", "sign in, or send a bearer"))
        resource = None
        if resource_param is not None:
            if resource_param not in request.path_params:
                raise RuntimeError(f"the route has no path parameter {resource_param}")
            resource = str(request.path_params[resource_param])
        decision = auth.roles.decide(principal.roles, permission, resource, bound=bound)
        if not decision.allowed:
            on = "" if resource is None else f" on {resource!r}"
            raise _http(Refusal(403, "Forbidden", f"you may not {permission}{on}"))
        return replace(principal, resource=decision.resource)

    return dependency


def _http(refusal: Refusal) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if refusal.status == 401 else None
    return HTTPException(refusal.status, refusal.detail, headers=headers)
