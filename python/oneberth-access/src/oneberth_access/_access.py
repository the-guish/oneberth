# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Who is asking, the dependency that checks a permission, and the /auth routes.

The backend signs a person in: it is a confidential client of the provider, on
Authlib, and the browser holds a sealed cookie that no script can read. A
service or a CLI sends an access token of the provider as a bearer. Nothing is
stored here. See docs/specs/access.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx2
import jwt
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, FastAPI, Request
from joserfc.errors import JoseError
from starlette.responses import JSONResponse, RedirectResponse, Response

from oneberth_access._checks import Refusal, bearer_of, cookie_names, safe_return_to
from oneberth_access._config import Config, Provider, load_config
from oneberth_access._cookies import (
    ACCESS_KEY,
    MAX_COOKIE,
    PENDING_KEY,
    AccessMiddleware,
    Seal,
)
from oneberth_access._policy import Policy
from oneberth_access._principal import Principal, kind_of
from oneberth_access._tokens import (
    ALGORITHMS,
    LEEWAY,
    RETRY_SECONDS,
    TIMEOUT_SECONDS,
    Bearers,
    ProviderUnavailable,
    TokenRefused,
)

log = logging.getLogger("oneberth_access")

LOGIN_SECONDS = 600
"""How long a person has to come back from the provider's page."""
RECENT_SECONDS = 60.0
"""How long the answer of a recheck serves the requests that hold the cookie
of before it. A page sends several requests at once, and each holds that one."""
_KEPT_CLAIMS = ("iss", "sub", "name", "preferred_username", "email", "email_verified")
"""What the session keeps of the ID token, besides the roles."""
_TRANSIENT = frozenset({"server_error", "temporarily_unavailable"})
_PRINCIPAL = "oneberth_access.principal"

Session = dict[str, Any]


class Access:
    """Sign-in, sessions and roles for one FastAPI application."""

    def __init__(
        self,
        config: Config,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """``transport`` replaces the network, and ``clock`` the time of a
        session, for tests."""
        self.config = config
        self.policy = Policy(config.policy)
        self._clock = clock
        self._transport = transport
        self._session_cookie, self._login_cookie, _ = cookie_names(config.public_url)
        self._seal = Seal(config.session_secret) if config.session_secret else None
        self._oauth = OAuth()
        for p in config.providers:
            if not p.signs_in:
                continue
            client_kwargs: dict[str, Any] = {
                "scope": " ".join(p.scopes),
                "code_challenge_method": "S256",
                "timeout": TIMEOUT_SECONDS,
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
        self._rechecks: dict[str, asyncio.Task[Session | None]] = {}
        self._recent: dict[str, tuple[float, Session | None]] = {}
        self._local: Principal | None = None
        if config.local_roles is not None:
            unknown = sorted(
                set(config.local_roles) - self.policy.known(config.local_roles)
            )
            if unknown:
                raise ValueError(f"local_roles names roles the policy lacks: {unknown}")
            claims = {"sub": "local", "name": "Local", "iss": config.public_url}
            self._local = Principal.of(claims, frozenset(config.local_roles), "person")
            log.warning(
                "local mode: nobody signs in, and every request holds the roles %s",
                sorted(config.local_roles),
            )
        self.router = self._routes()

    @classmethod
    def from_file(cls, path: str | os.PathLike[str]) -> Access:
        """The ``Access`` of a TOML configuration file."""
        return cls(load_config(path))

    def install(self, app: FastAPI) -> None:
        """Add the checks on a request, the cookies, the refusals and /auth."""
        app.add_middleware(AccessMiddleware, access=self)
        app.add_exception_handler(Refusal, _answer)
        app.include_router(self.router)

    async def principal_of(self, request: Request) -> Principal | None:
        """Who is asking; ``None`` for nobody. ``Refusal`` for a bearer that
        proves nothing, or that cannot be judged now."""
        if _PRINCIPAL not in request.scope:
            request.scope[_PRINCIPAL] = await self._principal(request)
        found: Principal | None = request.scope[_PRINCIPAL]
        return found

    async def _principal(self, request: Request) -> Principal | None:
        if self._local is not None:
            return self._local
        token = bearer_of(request.headers.get("authorization"))
        if token is None:
            session = await self._session(request)
            if session is None:
                return None
            return Principal.of(
                session["claims"], frozenset(session["roles"]), "person"
            )
        try:
            provider, claims = await self._bearers.verify(token)
        except TokenRefused as refused:
            challenge = f'Bearer error="invalid_token", error_description="{refused}"'
            raise Refusal(
                401, "Unauthenticated", str(refused), {"WWW-Authenticate": challenge}
            ) from None
        except ProviderUnavailable:
            raise Refusal(
                503,
                "ProviderUnavailable",
                "the identity provider is out of reach",
                {"Retry-After": str(int(RETRY_SECONDS))},
            ) from None
        roles = self.policy.known(provider.roles_of(claims))
        return Principal.of(claims, roles, kind_of(claims))

    # The session: a sealed cookie, checked with the provider as it ages.

    def _opened(self, request: Request) -> Session | None:
        if self._seal is None:
            return None
        value = request.cookies.get(self._session_cookie)
        session = self._seal.open("session", value, self.config.session_hours * 3600)
        if session is None or session["end"] <= self._clock():
            return None
        if self.config.provider(session["provider"]) is None:
            return None  # a provider the configuration no longer names
        return session

    async def _session(self, request: Request) -> Session | None:
        session = self._opened(request)
        if session is None or not session["refresh"]:
            return session
        if self._clock() - session["checked"] < self.config.recheck_minutes * 60:
            return session
        fresh = await self._rechecked(session)
        if fresh != session:
            self._keep(request, fresh)
        return fresh

    async def _rechecked(self, session: Session) -> Session | None:
        """The session as the provider sees it now; ``None`` once it is over.

        The requests of one page arrive together, each with the same cookie. One
        of them asks the provider, and its answer serves the others.
        """
        key = hashlib.sha256(session["refresh"].encode()).hexdigest()
        now = time.monotonic()
        self._recent = {k: v for k, v in self._recent.items() if v[0] > now}
        if key in self._recent:
            return self._recent[key][1]
        task = self._rechecks.get(key)
        if task is None:
            task = asyncio.ensure_future(self._recheck(key, session))
            self._rechecks[key] = task
            task.add_done_callback(lambda _: self._rechecks.pop(key, None))
        return await asyncio.shield(task)

    async def _recheck(self, key: str, session: Session) -> Session | None:
        provider = self.config.provider(session["provider"])
        client = self._oauth.create_client(session["provider"])
        result: Session | None = None
        lasts = RECENT_SECONDS
        try:
            if provider is None or client is None:
                raise OAuthError("unknown_provider")
            token = await client.fetch_access_token(
                grant_type="refresh_token", refresh_token=session["refresh"]
            )
            result = {**session, "checked": self._clock()}
            if token.get("refresh_token"):
                result["refresh"] = token["refresh_token"]
            if "id_token" in token:
                claims = dict(await self._id_token(client, provider, token, None))
                if claims["sub"] != session["claims"]["sub"]:
                    raise OAuthError("another_subject")
                result.update(_of_claims(provider, claims, self.policy))
        except OAuthError as error:
            if error.error in _TRANSIENT:
                result, lasts = session, RETRY_SECONDS
            else:  # the provider says no: the session is over
                log.info(
                    "session of %s ended: %s", session["claims"]["sub"], error.error
                )
                result = None
        except (JoseError, jwt.PyJWTError, KeyError, TypeError) as error:
            log.warning("session of %s ended: %r", session["claims"]["sub"], error)
            result = None
        except (httpx2.HTTPError, ValueError) as error:
            # The provider is out of reach. The session serves as it is, and the
            # provider is left alone for a moment.
            log.warning("provider %s: %r", session["provider"], error)
            result, lasts = session, RETRY_SECONDS
        self._recent[key] = (time.monotonic() + lasts, result)
        return result

    async def _id_token(
        self,
        client: Any,
        provider: Provider,
        token: Mapping[str, Any],
        nonce: str | None,
    ) -> Mapping[str, Any]:
        """The verified claims of the ID token of a token answer."""
        if jwt.get_unverified_header(token["id_token"]).get("alg") not in ALGORITHMS:
            raise jwt.InvalidAlgorithmError(
                "the ID token's algorithm is not asymmetric"
            )
        claims: Mapping[str, Any] = await client.parse_id_token(
            token,
            nonce=nonce,
            claims_options={"iss": {"essential": True, "value": provider.issuer}},
            leeway=LEEWAY,
        )
        return claims

    def _keep(self, request: Request, session: Session | None) -> None:
        """Set the session cookie on the answer, or clear it."""
        pending = request.scope[PENDING_KEY]
        if session is None or self._seal is None:
            pending[self._session_cookie] = ("", 0, "Strict")
            return
        value = self._seal.seal("session", session)
        if len(value) > MAX_COOKIE and session["refresh"]:
            log.warning(
                "the session of %s does not fit a cookie with its refresh token: "
                "it is kept without one, and is not checked with the provider",
                session["claims"]["sub"],
            )
            value = self._seal.seal("session", {**session, "refresh": None})
        if len(value) > MAX_COOKIE:
            raise ValueError("the session does not fit a cookie")
        seconds = max(int(session["end"] - self._clock()), 1)
        pending[self._session_cookie] = (value, seconds, "Strict")

    # The /auth routes.

    def _routes(self) -> APIRouter:
        router = APIRouter(prefix="/auth", tags=["auth"])

        @router.get("/session")
        async def session(request: Request) -> Response:
            try:
                principal = await self.principal_of(request)
            except Refusal:
                principal = None
            body = {
                "principal": None if principal is None else _describe(principal),
                "permissions": []
                if principal is None
                else [
                    {"resource": resource, "action": action}
                    for resource, action in self.policy.grants(principal.roles)
                ],
                "providers": [
                    {
                        "id": p.id,
                        "title": p.title or p.id,
                        "login": f"/auth/login/{p.id}",
                    }
                    for p in self.config.providers
                    if p.signs_in
                ],
                "local": self.config.local,
            }
            return JSONResponse(body, headers={"Cache-Control": "no-store"})

        @router.get("/login/{provider}", include_in_schema=False)
        async def login(
            provider: str, request: Request, return_to: str | None = None
        ) -> Response:
            found, client, seal = self._client(provider)
            state: dict[str, Any] = {"return_to": safe_return_to(return_to)}
            try:
                await _metadata(found, client)
                answer: Response = await client.authorize_redirect(
                    _with_session(request, state),
                    f"{self.config.public_url}/auth/callback/{provider}",
                )
            except (httpx2.HTTPError, ValueError) as error:
                log.warning("provider %s: %r", provider, error)
                raise Refusal(
                    503, "ProviderUnavailable", "the identity provider is out of reach"
                ) from None
            request.scope[PENDING_KEY][self._login_cookie] = (
                seal.seal("login", state),
                LOGIN_SECONDS,
                # The provider sends the browser back from another site, and the
                # callback needs this cookie: Lax, and gone after the callback.
                "Lax",
            )
            return answer

        @router.get("/callback/{provider}", include_in_schema=False)
        async def callback(provider: str, request: Request) -> Response:
            found, client, seal = self._client(provider)
            sealed = request.cookies.get(self._login_cookie)
            state = seal.open("login", sealed, LOGIN_SECONDS) or {}
            request.scope[PENDING_KEY][self._login_cookie] = ("", 0, "Lax")
            try:
                await _metadata(found, client)
                token = await client.authorize_access_token(
                    _with_session(request, state),
                    claims_options={"iss": {"essential": True, "value": found.issuer}},
                    leeway=LEEWAY,
                )
                # Authlib verified the signature, iss, aud, exp and the nonce.
                claims = dict(token["userinfo"])
                if (
                    jwt.get_unverified_header(token["id_token"]).get("alg")
                    not in ALGORITHMS
                ):
                    raise ValueError("the ID token's algorithm is not asymmetric")
                now = self._clock()
                self._keep(
                    request,
                    {
                        "provider": found.id,
                        **_of_claims(found, claims, self.policy),
                        "refresh": token.get("refresh_token"),
                        "checked": now,
                        "end": now + self.config.session_hours * 3600,
                    },
                )
            except (OAuthError, JoseError, jwt.PyJWTError, httpx2.HTTPError) as error:
                log.info("sign-in through %s failed: %r", provider, error)
                raise Refusal(
                    400, "SignInFailed", f"the sign-in failed: {error}"
                ) from None
            except (KeyError, TypeError, ValueError) as error:
                log.warning("sign-in through %s failed: %r", provider, error)
                raise Refusal(
                    400, "SignInFailed", "the provider's answer is not a sign-in"
                ) from None
            return RedirectResponse(safe_return_to(state.get("return_to")), 303)

        @router.post("/logout", status_code=204)
        async def logout(request: Request) -> Response:
            session = self._opened(request)
            request.scope[PENDING_KEY][self._session_cookie] = ("", 0, "Strict")
            if session is not None and session["refresh"]:
                await self._revoke(session)
            return Response(status_code=204)

        return router

    def _client(self, provider: str) -> tuple[Provider, Any, Seal]:
        found = self.config.provider(provider)
        client = self._oauth.create_client(provider)
        if found is None or client is None or self._seal is None:
            raise Refusal(
                404, "NoProvider", f"no provider {provider!r} signs people in here"
            )
        return found, client, self._seal

    async def _revoke(self, session: Session) -> None:
        """Tell the provider the session is over (RFC 7009), so that a copy of
        the cookie ends at its next check. A provider without the endpoint, or
        out of reach, leaves the copy its remaining minutes."""
        found, client, _ = self._client(session["provider"])
        try:
            endpoint = (await client.load_server_metadata()).get("revocation_endpoint")
            if not isinstance(endpoint, str):
                return
            async with httpx2.AsyncClient(
                transport=self._transport, timeout=TIMEOUT_SECONDS
            ) as http:
                await http.post(
                    endpoint,
                    data={
                        "token": session["refresh"],
                        "token_type_hint": "refresh_token",
                    },
                    auth=(found.client_id, found.client_secret),
                )
        except (httpx2.HTTPError, ValueError) as error:
            log.warning(
                "provider %s: the sign-out did not reach it: %r", found.id, error
            )


async def _metadata(provider: Provider, client: Any) -> None:
    """The provider's metadata names the configured issuer, or nothing goes on."""
    named = (await client.load_server_metadata()).get("issuer")
    if named != provider.issuer:
        raise ValueError(
            f"the discovery names issuer {named!r}, not {provider.issuer!r}"
        )


def _with_session(request: Request, state: dict[str, Any]) -> Request:
    """The request as Authlib wants it: with a ``session`` to keep the pending
    sign-in in. Here that is the content of the sign-in cookie."""
    return Request({**request.scope, "session": state}, request.receive)


def _of_claims(
    provider: Provider, claims: Mapping[str, Any], policy: Policy
) -> Session:
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise ValueError("the ID token has no sub claim")
    return {
        "claims": {k: claims[k] for k in _KEPT_CLAIMS if k in claims},
        "roles": sorted(policy.known(provider.roles_of(claims))),
    }


def _describe(principal: Principal) -> dict[str, Any]:
    return {
        "subject": principal.subject,
        "issuer": principal.issuer,
        "name": principal.name,
        "email": principal.email,
        "kind": principal.kind,
        "roles": sorted(principal.roles),
    }


async def _answer(request: Request, refusal: Exception) -> Response:
    assert isinstance(refusal, Refusal)
    return refusal.response()


def _access_of(request: Request) -> Access:
    access = request.scope.get(ACCESS_KEY)
    if not isinstance(access, Access):
        raise RuntimeError("require needs Access.install on the application")
    return access


async def signed_in(request: Request) -> Principal:
    """A FastAPI dependency: who is asking, or a 401."""
    principal = await _access_of(request).principal_of(request)
    if principal is None:
        raise Refusal(
            401,
            "Unauthenticated",
            "sign in, or send a bearer",
            {"WWW-Authenticate": "Bearer"},
        )
    return principal


def require(resource: str, action: str) -> Callable[[Request], Awaitable[Principal]]:
    """A FastAPI dependency: who is asking, once a role of theirs may take the
    action on the resource. A 401 without a principal, a 403 without the role."""

    async def dependency(request: Request) -> Principal:
        principal = await signed_in(request)
        if not _access_of(request).policy.allows(principal.roles, resource, action):
            raise Refusal(
                403,
                "Forbidden",
                f"no role allows {action} on {resource}",
                {"WWW-Authenticate": 'Bearer error="insufficient_scope"'},
            )
        return principal

    return dependency
