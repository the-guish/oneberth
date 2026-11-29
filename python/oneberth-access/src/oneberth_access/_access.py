# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Who is asking, the dependencies that need a person signed in or a
permission, the /auth routes, with the page helper ``/auth/oneberth.js``, and
the calls to other applications.

The backend signs a person in: it is a confidential client of the identity
provider, on Authlib. The session is read and written through ``Sessions``:
load, save and end. A request with a bearer credential is the call of
another application, and ``Callers`` says which.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Any

import httpx2
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, FastAPI, Request
from joserfc import jws
from joserfc.errors import JoseError, UnsupportedAlgorithmError
from starlette.responses import JSONResponse, RedirectResponse, Response

from oneberth_access._calls import Callers, SecretCallers, SecretProof
from oneberth_access._checks import Refusal, bearer_of, cookie_names, safe_return_to
from oneberth_access._config import Config, icon_type, load_config
from oneberth_access._cookies import ACCESS_KEY, PENDING_KEY, AccessMiddleware, Seal
from oneberth_access._errors import ConfigError
from oneberth_access._principal import Principal
from oneberth_access._sessions import CookieSessions, Session, Sessions

log = logging.getLogger("oneberth_access")

ALGORITHMS = frozenset(
    {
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
    }
)
"""The ID token's algorithms: asymmetric alone, never ``none``, never a shared
secret."""
LEEWAY = 30
"""Seconds of clock difference allowed on ``exp``, ``nbf`` and ``iat``."""
RETRY_SECONDS = 10.0
"""After the identity provider fails, it is not asked again for this long."""
TIMEOUT_SECONDS = 5.0
"""The longest wait for one answer of the identity provider."""
LOGIN_SECONDS = 600
"""How long a person has to come back from the identity provider's page."""
RECENT_SECONDS = 60.0
"""How long the answer of a recheck serves the requests that hold the cookie
of before it. A page sends several requests at once, and each holds that one."""
_KEPT_CLAIMS = ("iss", "sub", "name", "preferred_username", "email", "email_verified")
"""What the session keeps of the ID token, besides the groups that give a role."""
_TRANSIENT = frozenset({"server_error", "temporarily_unavailable"})
_PRINCIPAL = "oneberth_access.principal"
_CLIENT = "identity_provider"
"""The name of the identity provider's client in Authlib's registry."""
_PAGE = files("oneberth_access") / "page"
"""The files that the /auth routes serve to the application's page."""
USER_HEADER = "Oneberth-User"
"""The header of a call that names its user, by the subject of the identity
provider."""


class Access:
    """Sign-in and the session, for one FastAPI application."""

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
        self._clock = clock
        self._transport = transport
        session_cookie, self._login_cookie, _ = cookie_names(config.public_url)
        self._seal = Seal(config.session_secret)
        self._sessions: Sessions = CookieSessions(
            self._seal,
            cookie=session_cookie,
            issuer=config.identity_provider.issuer,
            session_hours=config.session_hours,
            clock=clock,
        )
        idp = config.identity_provider
        client_kwargs: dict[str, Any] = {
            "scope": " ".join(idp.scopes),
            "code_challenge_method": "S256",
            "timeout": TIMEOUT_SECONDS,
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        oauth = OAuth()
        oauth.register(
            _CLIENT,
            client_id=idp.client_id,
            client_secret=idp.client_secret,
            server_metadata_url=idp.metadata_url,
            client_kwargs=client_kwargs,
        )
        self._client: Any = oauth.create_client(_CLIENT)
        self._callers: Callers = SecretCallers(config.callers)
        self._rechecks: dict[str, asyncio.Task[Session | None]] = {}
        self._recent: dict[str, tuple[float, Session | None]] = {}
        self._unknown_warned: set[str] = set()
        self.router = self._routes()

    @classmethod
    def from_file(cls, path: str | os.PathLike[str]) -> Access:
        """The ``Access`` of a TOML configuration file."""
        return cls(load_config(path))

    def install(self, app: FastAPI) -> None:
        """Add the checks on a request, the cookies, the refusals and /auth,
        with the page helper."""
        app.add_middleware(AccessMiddleware, access=self)
        app.add_exception_handler(Refusal, _answer)
        app.include_router(self.router)

    async def principal_of(self, request: Request) -> Principal | None:
        """Who is asking; ``None`` for nobody."""
        if _PRINCIPAL not in request.scope:
            request.scope[_PRINCIPAL] = await self._principal(request)
        found: Principal | None = request.scope[_PRINCIPAL]
        return found

    @asynccontextmanager
    async def calling(
        self, name: str, *, user: Principal | str | None = None
    ) -> AsyncIterator[httpx2.AsyncClient]:
        """A client for the application that ``[calls.<name>]`` names. The
        client proves this application, and names ``user`` when given: a
        principal or a subject. Without a user, the call acts as this
        application's system user there::

            async with access.calling("todo", user=who) as todo:
                await todo.post("/api/items", json={"description": "…"})
        """
        call = self.config.calls.get(name)
        if call is None:
            raise ConfigError(f"the configuration has no call {name!r}: [calls.{name}]")
        headers = {}
        if user is not None:
            subject = user.subject if isinstance(user, Principal) else user
            if not isinstance(subject, str) or not subject:
                raise ValueError("a call names its user by a non-empty subject")
            headers[USER_HEADER] = subject
        async with httpx2.AsyncClient(
            base_url=call.url,
            auth=SecretProof(call.secret, call.url),
            headers=headers,
            timeout=TIMEOUT_SECONDS,
            transport=self._transport,
        ) as client:
            yield client

    async def _principal(self, request: Request) -> Principal | None:
        credential = bearer_of(request.headers.get("authorization"))
        if credential is not None:
            return await self._called(request, credential)
        session = await self._session(request)
        if session is None:
            return None
        roles = self.config.roles.roles_of(session["groups"])
        return Principal.of(
            session["claims"], roles, self.config.roles.permissions_of(roles)
        )

    async def _called(self, request: Request, credential: str) -> Principal | None:
        """The user of another application's call: the user it names, or its
        system user. ``None`` when the credential proves no caller."""
        if not credential:
            return None
        application = await self._callers.application_of(credential)
        if application is None:
            return None
        user = request.headers.get(USER_HEADER)
        if user is not None and not user:
            return None
        subject = application if user is None else user
        roles = self.config.roles.roles_of_application(application)
        log.info(
            "call of %s as %s: %s %s",
            application,
            subject,
            request.method,
            request.url.path,
        )
        return Principal(
            issuer=self.config.identity_provider.issuer,
            subject=subject,
            name=subject,
            email=None,
            roles=roles,
            permissions=self.config.roles.permissions_of(roles),
            application=application,
        )

    def _check_known(self, permission: str) -> None:
        """Warn once of a permission that no role holds: a typo, or no roles
        file."""
        if permission in self.config.roles.permissions:
            return
        if permission not in self._unknown_warned:
            self._unknown_warned.add(permission)
            log.warning(
                "require(%r): no role of the roles file holds this permission, "
                "so every request for it is refused",
                permission,
            )

    # The session, checked with the identity provider as it ages.

    async def _session(self, request: Request) -> Session | None:
        session = await self._sessions.load(request)
        if session is None or not session["refresh"]:
            return session
        if self._clock() - session["checked"] < self.config.recheck_minutes * 60:
            return session
        fresh = await self._rechecked(session)
        if fresh is None:
            await self._sessions.end(request)
        elif fresh != session:
            await self._sessions.save(request, fresh)
        return fresh

    async def _rechecked(self, session: Session) -> Session | None:
        """The session as the identity provider sees it now; ``None`` once it
        is over.

        The requests of one page arrive together, each with the same cookie. One
        of them asks the identity provider, and its answer serves the others.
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
        result: Session | None = None
        lasts = RECENT_SECONDS
        try:
            token = await self._client.fetch_access_token(
                grant_type="refresh_token", refresh_token=session["refresh"]
            )
            result = {**session, "checked": self._clock()}
            if token.get("refresh_token"):
                result["refresh"] = token["refresh_token"]
            if "id_token" in token:
                claims = dict(await self._id_token(token))
                if claims["sub"] != session["claims"]["sub"]:
                    raise OAuthError("another_subject")
                result.update(self._of_claims(claims))
        except OAuthError as error:
            if error.error in _TRANSIENT:
                result, lasts = session, RETRY_SECONDS
            else:  # the identity provider says no: the session is over
                log.info(
                    "session of %s ended: %s", session["claims"]["sub"], error.error
                )
                result = None
        except (JoseError, KeyError, TypeError) as error:
            log.warning("session of %s ended: %r", session["claims"]["sub"], error)
            result = None
        except (httpx2.HTTPError, ValueError) as error:
            # The identity provider is out of reach. The session serves as it
            # is, and the identity provider is left alone for a moment.
            log.warning(
                "identity provider %s: %r", self.config.identity_provider.issuer, error
            )
            result, lasts = session, RETRY_SECONDS
        self._recent[key] = (time.monotonic() + lasts, result)
        return result

    async def _id_token(self, token: Mapping[str, Any]) -> Mapping[str, Any]:
        """The verified claims of the ID token of a refresh's answer."""
        _check_algorithm(token["id_token"])
        claims: Mapping[str, Any] = await self._client.parse_id_token(
            token,
            nonce=None,
            claims_options={
                "iss": {
                    "essential": True,
                    "value": self.config.identity_provider.issuer,
                }
            },
            leeway=LEEWAY,
        )
        return claims

    # The /auth routes.

    def _routes(self) -> APIRouter:
        router = APIRouter(prefix="/auth", tags=["auth"])

        @router.get("/session")
        async def session(request: Request) -> Response:
            principal = await self.principal_of(request)
            body = {"principal": None if principal is None else _describe(principal)}
            return JSONResponse(body, headers={"Cache-Control": "no-store"})

        @router.get("/login", include_in_schema=False)
        async def login(request: Request, return_to: str | None = None) -> Response:
            state: dict[str, Any] = {"return_to": safe_return_to(return_to)}
            try:
                await self._metadata()
                answer: Response = await self._client.authorize_redirect(
                    _with_session(request, state),
                    f"{self.config.public_url}/auth/callback",
                )
            except (httpx2.HTTPError, ValueError) as error:
                log.warning(
                    "identity provider %s: %r",
                    self.config.identity_provider.issuer,
                    error,
                )
                raise Refusal(
                    503,
                    "IdentityProviderUnavailable",
                    "the identity provider is out of reach",
                ) from None
            request.scope[PENDING_KEY][self._login_cookie] = (
                self._seal.seal("login", state),
                LOGIN_SECONDS,
                # The identity provider sends the browser back from another
                # site, and the callback needs this cookie: Lax, and gone after
                # the callback.
                "Lax",
            )
            return answer

        @router.get("/callback", include_in_schema=False)
        async def callback(request: Request) -> Response:
            idp = self.config.identity_provider
            sealed = request.cookies.get(self._login_cookie)
            state = self._seal.open("login", sealed, LOGIN_SECONDS) or {}
            request.scope[PENDING_KEY][self._login_cookie] = ("", 0, "Lax")
            try:
                await self._metadata()
                token = await self._client.authorize_access_token(
                    _with_session(request, state),
                    claims_options={"iss": {"essential": True, "value": idp.issuer}},
                    leeway=LEEWAY,
                )
                # Authlib verified the signature, iss, aud, exp and the nonce.
                claims = dict(token["userinfo"])
                _check_algorithm(token["id_token"])
                now = self._clock()
                await self._sessions.save(
                    request,
                    {
                        **self._of_claims(claims),
                        "refresh": token.get("refresh_token"),
                        "checked": now,
                        "end": now + self.config.session_hours * 3600,
                    },
                )
            except (OAuthError, JoseError, httpx2.HTTPError) as error:
                log.info("sign-in failed: %r", error)
                raise Refusal(
                    400, "SignInFailed", f"the sign-in failed: {error}"
                ) from None
            except (KeyError, TypeError, ValueError) as error:
                log.warning("sign-in failed: %r", error)
                raise Refusal(
                    400,
                    "SignInFailed",
                    "the identity provider's answer is not a sign-in",
                ) from None
            return RedirectResponse(safe_return_to(state.get("return_to")), 303)

        # The page helper, and the end of a sign-in in a new window. Each one
        # is a file of the package, read once.

        helper = (_PAGE / "oneberth.js").read_bytes()
        signed_in_page = (_PAGE / "signed-in.html").read_bytes()
        signed_in_script = (_PAGE / "signed-in.js").read_bytes()

        @router.get("/oneberth.js", include_in_schema=False)
        async def page_helper() -> Response:
            return Response(helper, media_type="text/javascript")

        @router.get("/signed-in", include_in_schema=False)
        async def signed_in_route() -> Response:
            return Response(signed_in_page, media_type="text/html")

        @router.get("/signed-in.js", include_in_schema=False)
        async def signed_in_route_script() -> Response:
            return Response(signed_in_script, media_type="text/javascript")

        # What the application says of itself to the shell. The shell's page
        # asks from its own origin, with no credentials.

        application = self.config.application
        described = {
            "title": application.title,
            "icon": None
            if application.icon is None
            else f"{self.config.public_url}/auth/icon",
        }
        shell = self.config.shell
        cors = {} if shell is None else {"Access-Control-Allow-Origin": shell}
        icon = None if application.icon is None else application.icon.read_bytes()

        @router.get("/application", include_in_schema=False)
        async def application_route() -> Response:
            return JSONResponse(described, headers=cors)

        @router.get("/icon", include_in_schema=False)
        async def icon_route() -> Response:
            if icon is None or application.icon is None:
                raise Refusal(404, "NotFound", "the application has no icon")
            return Response(icon, media_type=icon_type(application.icon))

        @router.post("/logout", status_code=204)
        async def logout(request: Request) -> Response:
            session = await self._sessions.load(request)
            await self._sessions.end(request)
            if session is not None and session["refresh"]:
                await self._revoke(session)
            return Response(status_code=204)

        return router

    def _of_claims(self, claims: Mapping[str, Any]) -> Session:
        """What the session keeps of an ID token. The groups that give no role
        stay out, which keeps the cookie small."""
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise ValueError("the ID token has no sub claim")
        groups = self.config.identity_provider.groups_of(claims)
        return {
            "claims": {k: claims[k] for k in _KEPT_CLAIMS if k in claims},
            "groups": sorted(self.config.roles.named_groups(groups)),
        }

    async def _metadata(self) -> None:
        """The identity provider's metadata names the configured issuer, or
        nothing goes on."""
        issuer = self.config.identity_provider.issuer
        named = (await self._client.load_server_metadata()).get("issuer")
        if named != issuer:
            raise ValueError(f"the discovery names issuer {named!r}, not {issuer!r}")

    async def _revoke(self, session: Session) -> None:
        """Tell the identity provider the session is over (RFC 7009), so that a
        copy of the cookie ends at its next check. An identity provider without
        the endpoint, or out of reach, leaves the copy its remaining minutes."""
        idp = self.config.identity_provider
        try:
            metadata = await self._client.load_server_metadata()
            endpoint = metadata.get("revocation_endpoint")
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
                    auth=(idp.client_id, idp.client_secret),
                )
        except (httpx2.HTTPError, ValueError) as error:
            log.warning(
                "identity provider %s: the sign-out did not reach it: %r",
                idp.issuer,
                error,
            )


def _check_algorithm(id_token: str) -> None:
    """An ID token signed with a shared secret, or with none, proves nothing."""
    header = jws.extract_compact(id_token.encode()).protected
    if header.get("alg") not in ALGORITHMS:
        raise UnsupportedAlgorithmError("the ID token's algorithm is not asymmetric")


def _with_session(request: Request, state: dict[str, Any]) -> Request:
    """The request as Authlib wants it: with a ``session`` to keep the pending
    sign-in in. Here that is the content of the sign-in cookie."""
    return Request({**request.scope, "session": state}, request.receive)


def _describe(principal: Principal) -> dict[str, Any]:
    return {
        "subject": principal.subject,
        "issuer": principal.issuer,
        "name": principal.name,
        "email": principal.email,
        "roles": sorted(principal.roles),
        "permissions": sorted(principal.permissions),
    }


async def _answer(request: Request, refusal: Exception) -> Response:
    assert isinstance(refusal, Refusal)
    return refusal.response()


async def signed_in(request: Request) -> Principal:
    """A FastAPI dependency: who is asking, or a 401."""
    return await _signed_in(_access_of(request, "signed_in"), request)


def require(permission: str) -> Callable[[Request], Awaitable[Principal]]:
    """A FastAPI dependency: who is asking, when a role of theirs holds
    ``permission``. Nobody signed in gets a 401, and anybody else a 403::

        @app.get("/reports")
        def reports(who: Annotated[Principal, Depends(require("reports:read"))]):
    """
    if not isinstance(permission, str) or not permission:
        raise ValueError("require needs a permission: a non-empty string")

    async def permitted(request: Request) -> Principal:
        access = _access_of(request, "require")
        access._check_known(permission)
        principal = await _signed_in(access, request)
        if permission not in principal.permissions:
            raise Refusal(403, "Forbidden", f"this needs the permission {permission}")
        return principal

    return permitted


def _access_of(request: Request, dependency: str) -> Access:
    access = request.scope.get(ACCESS_KEY)
    if not isinstance(access, Access):
        raise RuntimeError(f"{dependency} needs Access.install on the application")
    return access


async def _signed_in(access: Access, request: Request) -> Principal:
    principal = await access.principal_of(request)
    if principal is None:
        raise Refusal(401, "Unauthenticated", "sign in first")
    return principal
