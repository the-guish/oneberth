# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The forwarding component: ``/<name>/`` served by another backend.

A backend that does not hold an application composes this in its place
(neorc-in-robinauts.md, "Forwarded")::

    compose_app(
        [
            new_console_webapp(...),
            forwarding_component(
                "neorc", roles=NEORC_ROLES, to="http://manager:8000", version="1.4.0"
            ),
        ],
        config=config,
        store=store,
    )

The composition applies its own checks first: the session, the ``Origin`` of a
write, the size of a body. The component then sends the method, the path, the
query and the body to the same address of the other backend, with the person's
credential as a bearer. It passes on a fixed list of headers, and never a
cookie. The answer goes back as it arrives.

The other backend decides the permission: this component's one route declares
``receiver_decides`` where an application's route declares a ``permit``.

The two backends are of one release. The component reads the other backend's
version of the application from its ``/health``, at its start and at each
health check. While that version is not the one this backend was built for, it
answers 503 with both versions.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response, StreamingResponse
from starlette.types import Scope

from oneberth.identity import AuthenticationError, Clock, RoleTable, system_clock
from oneberth.web._backend import backend_of
from oneberth.web._checks import bearer_of
from oneberth.web._component import (
    Component,
    Context,
    receiver_decides,
    while_connected,
)
from oneberth.web._errors import Refusal

log = logging.getLogger("oneberth.web")

FORWARD_TIMEOUT_SECONDS = 60.0
"""How long the component waits for the other backend to answer, and between
two parts of its answer, by default. Longer than the other backend's long
poll: neorc's is 25 seconds."""

CONNECT_SECONDS = 5.0
"""How long the component waits for a connection to the other backend."""

VERSION_SECONDS = 5.0
"""How long the component waits for the other backend's version."""

REREAD_AFTER = timedelta(seconds=5)
"""While the version read last is not the one expected, a request reads it
again once the last read is this old. A backend nobody asks for its health
then finds the other backend once it runs the expected version."""

FORWARDED_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")

REQUEST_HEADERS = (
    "accept",
    "accept-encoding",
    "accept-language",
    "content-type",
    "if-match",
    "if-none-match",
    "if-modified-since",
    "if-unmodified-since",
)
"""The headers of a request that the component passes on. ``Authorization`` is
its own, with the person's credential. A cookie is never passed on."""

RESPONSE_HEADERS = (
    "cache-control",
    "content-disposition",
    "content-encoding",
    "content-length",
    "content-type",
    "etag",
    "last-modified",
    "location",
    "retry-after",
    "vary",
    "www-authenticate",
)
"""The headers of an answer that the component passes back. Never
``Set-Cookie``."""


class _Forwarding:
    """What the component knows of the other backend, and its client to it."""

    def __init__(
        self,
        name: str,
        to: str,
        version: str,
        *,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None,
        clock: Clock,
    ) -> None:
        self.name = name
        self.to = to
        self.version = version
        self.timeout = timeout
        self.transport = transport
        self.clock = clock
        self.client: httpx.AsyncClient | None = None
        self.found: str | None = None
        """The other backend's version of the application, as read last."""
        self.problem = "it has not been asked yet"
        """Why ``found`` is ``None``."""
        self.read_at: datetime | None = None
        self._reading = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(self, context: Context) -> AsyncIterator[None]:
        # A jar that keeps no cookie: what the other backend sets for one
        # person never goes out with the request of another.
        jar = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
        async with httpx.AsyncClient(
            transport=self.transport,
            timeout=httpx.Timeout(self.timeout, connect=CONNECT_SECONDS),
            cookies=jar,
            follow_redirects=False,
        ) as client:
            self.client = client
            try:
                # The backend starts whatever the other one says: the rest of
                # it works while this component answers 503.
                await self.read_version()
                yield
            finally:
                self.client = None
                self.found = None
                self.problem = "this backend is not running"
                self.read_at = None

    @property
    def matches(self) -> bool:
        return self.found == self.version

    async def read_version(self) -> bool:
        """Read the other backend's version; whether it is the one expected."""
        async with self._reading:
            before = (self.found, self.problem)
            self.found, self.problem = await self._version()
            self.read_at = self.clock()
            if (self.found, self.problem) != before:
                if self.matches:
                    log.info(
                        "%s at %s runs %s, as expected", self.name, self.to, self.found
                    )
                else:
                    log.warning(
                        "%s is not forwarded to %s: %s",
                        self.name,
                        self.to,
                        self._refusal().detail,
                    )
            return self.matches

    async def health(self) -> bool:
        return await self.read_version()

    async def refusal(self) -> Refusal | None:
        """Why a request is not forwarded now; ``None`` when it is."""
        if not self.matches and (
            self.read_at is None or self.clock() - self.read_at >= REREAD_AFTER
        ):
            await self.read_version()
        return None if self.matches else self._refusal()

    def _refusal(self) -> Refusal:
        if self.found is None:
            return Refusal(
                503,
                "Unavailable",
                f"the version of the {self.name} backend is not known: {self.problem}",
            )
        return Refusal(
            503,
            "VersionMismatch",
            f"this backend is built for {self.name} {self.version}, and the "
            f"{self.name} backend runs {self.found}",
        )

    def refused(self, refusal: Refusal) -> JSONResponse:
        """A refusal for the versions, with both of them."""
        return JSONResponse(
            {
                "error": refusal.error,
                "detail": refusal.detail,
                "expected": self.version,
                "found": self.found,
            },
            status_code=refusal.status,
        )

    async def _version(self) -> tuple[str | None, str]:
        """The version the other backend's ``/health`` states for the
        application, or why there is none."""
        assert self.client is not None
        try:
            answer = await self.client.get(
                f"{self.to}/health",
                headers={"accept": "application/json"},
                timeout=VERSION_SECONDS,
            )
        except httpx.HTTPError as error:
            log.debug("%s/health was not read: %r", self.to, error)
            return None, "it does not answer"
        # A backend that is failing or starting answers 503, and states its
        # versions all the same.
        try:
            versions = answer.json()["versions"]
        except (ValueError, KeyError, TypeError):
            return None, "its /health states no versions"
        found = versions.get(self.name) if isinstance(versions, dict) else None
        if not isinstance(found, str):
            return None, f"its /health states no version of {self.name}"
        return found, ""

    def url_of(self, scope: Scope) -> str:
        """The address of a request at the other backend: the same path and
        query. Raises ``Refusal`` for a path that leaves ``/<name>/``."""
        raw = scope.get("raw_path")
        path = raw.decode("latin-1") if raw else quote(scope["path"])
        path = path.partition("?")[0]
        root = quote(scope.get("root_path", ""))
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        own = f"/{self.name}"
        if not path.startswith(own + "/") or any(
            unquote(segment) in (".", "..") or "\\" in unquote(segment)
            for segment in path.split("/")
        ):
            raise Refusal(404, "NotFound", "Not Found")
        query = scope.get("query_string", b"").decode("latin-1")
        return f"{self.to}{path}" + (f"?{query}" if query else "")

    async def forward(self, request: Request) -> Response:
        refusal = await self.refusal()
        if refusal is not None:
            return self.refused(refusal)
        assert self.client is not None
        backend = backend_of(request)
        secret = bearer_of(request.headers.get("authorization")) or request.cookies.get(
            backend.cookies.session
        )
        if not secret:
            raise AuthenticationError(
                "nobody is signed in: send a bearer, or sign in at /ui/"
            )
        url = self.url_of(request.scope)
        headers = [
            (name, value)
            for name in REQUEST_HEADERS
            for value in request.headers.getlist(name)
        ]
        if "accept-encoding" not in request.headers:
            # The answer goes back as its bytes are: ask for no encoding the
            # client did not ask for.
            headers.append(("accept-encoding", "identity"))
        headers.append(("authorization", f"Bearer {secret}"))
        body = await request.body()
        asked = self.client.build_request(
            request.method, url, headers=headers, content=body or None
        )
        try:
            answer = await while_connected(
                request, self.client.send(asked, stream=True)
            )
        except httpx.TimeoutException:
            return Refusal(
                504, "GatewayTimeout", f"the {self.name} backend did not answer in time"
            ).answer()
        except httpx.HTTPError as error:
            log.warning("%s %s was not forwarded: %r", request.method, url, error)
            return Refusal(
                502, "BadGateway", f"the {self.name} backend could not be reached"
            ).answer()
        if answer is None:  # the client left
            return Response(status_code=499)
        passed = StreamingResponse(_bytes_of(answer), status_code=answer.status_code)
        passed.raw_headers = [
            (name.encode("latin-1"), value.encode("latin-1"))
            for name in RESPONSE_HEADERS
            for value in answer.headers.get_list(name)
        ]
        return passed


async def _bytes_of(answer: httpx.Response) -> AsyncIterator[bytes]:
    """The body of an answer as it arrives, undecoded. The connection is
    released when the body ends, or when the client leaves."""
    try:
        async for chunk in answer.aiter_raw():
            yield chunk
    except httpx.HTTPError as error:
        # The status has gone out: the answer is cut short, as it was here.
        log.warning("an answer of %s was cut short: %r", answer.request.url, error)
    finally:
        await answer.aclose()


def forwarding_component(
    name: str,
    *,
    roles: RoleTable,
    to: str,
    version: str,
    timeout: float = FORWARD_TIMEOUT_SECONDS,
    transport: httpx.AsyncBaseTransport | None = None,
    clock: Clock = system_clock,
) -> Component:
    """The component that serves ``/<name>/`` by passing each request to the
    backend at ``to``.

    ``name`` is the application's name: both backends serve it at ``/<name>/``.
    ``roles`` is that application's table of roles. oneberth knows no
    application, and the backend needs the table to give its people the
    application's roles at sign-in. ``to`` is the address of the other
    backend, such as ``http://manager:8000``, with no path.

    ``version`` is the version of the application this backend was built for.
    The other backend states the version of its component at ``/health``, and
    the component forwards while the two are equal.

    ``timeout`` is how many seconds the component waits for the other backend
    to answer. Give it more than the other backend's longest long poll.
    ``transport`` and ``clock`` stand in for the network and the time in tests.
    """
    if roles.app != name:
        raise ValueError(
            f"the forwarding component {name!r} was given the roles of {roles.app!r}"
        )
    parts = urlsplit(to)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.path.strip("/")
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ValueError(
            f"{to!r} is not the address of a backend: http or https, a host, "
            "and no path"
        )
    if timeout <= 0:
        raise ValueError("the timeout is a number of seconds above zero")
    state = _Forwarding(
        name,
        to.rstrip("/"),
        version,
        timeout=timeout,
        transport=transport,
        clock=clock,
    )
    return Component(
        name,
        roles,
        _router(state),
        lifespan=state.lifespan,
        health=state.health,
        version=version,
    )


def _router(state: _Forwarding) -> APIRouter:
    """The one route of the component, for every path and method.

    The permission is the other backend's to decide, so the route declares
    ``receiver_decides``. To check permissions before forwarding instead, give
    this router one route per route of the other backend, each with its
    ``permit``: the rest of the component stays as it is.
    """
    router = APIRouter()

    async def forward(request: Request) -> Any:
        return await state.forward(request)

    router.add_api_route(
        "/{path:path}",
        forward,
        methods=list(FORWARDED_METHODS),
        dependencies=[Depends(receiver_decides)],
        include_in_schema=False,
        response_model=None,
    )
    return router
