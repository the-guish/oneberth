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
from urllib.parse import SplitResult, quote, unquote, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response, StreamingResponse
from starlette.types import Scope

from oneberth.identity import (
    AuthenticationError,
    Clock,
    RoleTable,
    ServiceTokenCheck,
    system_clock,
)
from oneberth.web._backend import backend_of
from oneberth.web._checks import bearer_of
from oneberth.web._component import (
    Component,
    Context,
    forwards,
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
    "content-security-policy",
    "content-type",
    "etag",
    "last-modified",
    "link",
    "location",
    "referrer-policy",
    "retry-after",
    "vary",
    "www-authenticate",
    "x-content-type-options",
    "x-frame-options",
)
"""The headers of an answer that the component passes back. Never
``Set-Cookie``. The security headers are the other backend's: a page that a
route there serves with headers of its own keeps them, as in a composition.
A ``Location`` at the other backend's address becomes a path of this one."""

_REQUEST_HEADERS = frozenset(name.encode() for name in REQUEST_HEADERS)
_RESPONSE_HEADERS = frozenset(name.encode() for name in RESPONSE_HEADERS)

REPEATED_METHODS = frozenset({"GET", "HEAD"})
"""The methods of a request that is sent once more when the other backend
drops its connection before it answers."""

_DROPPED = (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError)

KEEPALIVE_SECONDS = 2.0
"""How long the component keeps an idle connection to the other backend.
Shorter than the 5 seconds a backend on uvicorn keeps one: the component never
sends on a connection the other backend is closing."""

FORWARD_LIMITS = httpx.Limits(
    max_connections=None,
    max_keepalive_connections=20,
    keepalive_expiry=KEEPALIVE_SECONDS,
)
"""A forwarded request holds one connection on each side, a long poll for as
long as it waits. The component opens as many as the backend is asked for:
its own listener is what bounds them."""

READER_LIMITS = httpx.Limits(
    max_connections=2, max_keepalive_connections=1, keepalive_expiry=KEEPALIVE_SECONDS
)
"""The connections of the client that reads the version, and of the one that
reads the document: each has its own."""


class _Forwarding:
    """What the component knows of the other backend, and its clients to it."""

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
        self.origin = _origin(urlsplit(to))
        self.version = version
        self.timeout = timeout
        self.transport = transport
        self.clock = clock
        self.client: httpx.AsyncClient | None = None
        """The client that forwards. A long poll holds one of its connections."""
        self.reader: httpx.AsyncClient | None = None
        """The client that reads the version, and nothing else: no other
        request keeps a read of the version waiting."""
        self.librarian: httpx.AsyncClient | None = None
        """The client that reads the other backend's document."""
        self._document: tuple[str, Response] | None = None
        """The document read last, and the version it was read for."""
        self._fetching = asyncio.Lock()
        self._reads = 0
        """How many reads of the version have ended."""
        self.found: str | None = None
        """The other backend's version of the application, as read last."""
        self.problem = "it has not been asked yet"
        """Why ``found`` is ``None``."""
        self.read_at: datetime | None = None
        self._reading = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(self, context: Context) -> AsyncIterator[None]:
        async with (
            httpx.AsyncClient(
                transport=self.transport,
                timeout=httpx.Timeout(self.timeout, connect=CONNECT_SECONDS),
                limits=FORWARD_LIMITS,
                cookies=_no_cookies(),
                follow_redirects=False,
            ) as client,
            httpx.AsyncClient(
                transport=self.transport,
                timeout=VERSION_SECONDS,
                limits=READER_LIMITS,
                cookies=_no_cookies(),
                follow_redirects=False,
            ) as reader,
            httpx.AsyncClient(
                transport=self.transport,
                timeout=VERSION_SECONDS,
                limits=READER_LIMITS,
                cookies=_no_cookies(),
                follow_redirects=False,
            ) as librarian,
        ):
            self.client, self.reader, self.librarian = client, reader, librarian
            try:
                # The backend starts whatever the other one says: the rest of
                # it works while this component answers 503.
                await self.read_version()
                yield
            finally:
                self.client = self.reader = self.librarian = None
                self._document = None
                self.found = None
                self.problem = "this backend is not running"
                self.read_at = None

    @property
    def matches(self) -> bool:
        return self.found == self.version

    def _stale(self) -> bool:
        return self.read_at is None or self.clock() - self.read_at >= REREAD_AFTER

    async def read_version(self, *, stale_only: bool = False) -> bool:
        """Read the other backend's version; whether it is the one expected.

        A caller that waited for another's read takes that read's answer and
        reads nothing itself: callers at one time cost one read. With
        ``stale_only``, a read younger than ``REREAD_AFTER`` is taken too.
        """
        reads = self._reads
        async with self._reading:
            if self._reads != reads:
                return self.matches
            if stale_only and (self.matches or not self._stale()):
                return self.matches
            before = (self.found, self.problem)
            try:
                self.found, self.problem = await self._version()
            finally:
                self._reads += 1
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
        if not self.matches and self._stale():
            await self.read_version(stale_only=True)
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

    def _unreached(self, error: httpx.HTTPError, what: str) -> Refusal:
        """The answer for a request the other backend did not answer."""
        if isinstance(error, httpx.TimeoutException):
            return Refusal(
                504, "GatewayTimeout", f"the {self.name} backend did not answer in time"
            )
        log.warning("%s was not forwarded: %r", what, error)
        return Refusal(
            502, "BadGateway", f"the {self.name} backend could not be reached"
        )

    async def _version(self) -> tuple[str | None, str]:
        """The version the other backend's ``/health`` states for the
        application, or why there is none."""
        assert self.reader is not None
        asked = self.reader.build_request(
            "GET", f"{self.to}/health", headers={"accept": "application/json"}
        )
        try:
            answer = await _send(self.reader, asked)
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

    async def document(self) -> Response:
        """The other backend's OpenAPI document of the application. It asks
        for no principal, as the document of a composed application does.

        Read once for the version found: whoever asks, however often, costs
        the other backend one request per version.
        """
        if self.librarian is None:
            # Nothing but the document is asked for before the start: its
            # address asks for no principal, so the gate lets it through.
            return Refusal(
                503, "Unavailable", "the backend is starting or stopping"
            ).answer()
        refusal = await self.refusal()
        if refusal is not None:
            return self.refused(refusal)
        async with self._fetching:
            librarian, found = self.librarian, self.found
            if librarian is None or found is None:
                return Refusal(
                    503, "Unavailable", "the backend is starting or stopping"
                ).answer()
            if self._document is not None and self._document[0] == found:
                return self._document[1]
            url = f"{self.to}/{self.name}/openapi.json"
            asked = librarian.build_request(
                "GET", url, headers={"accept": "application/json"}
            )
            try:
                answer = await _send(librarian, asked)
            except httpx.HTTPError as error:
                return self._unreached(error, f"GET {url}").answer()
            document = Response(
                answer.content,
                status_code=answer.status_code,
                media_type=answer.headers.get("content-type"),
                headers={"cache-control": "no-cache"},
            )
            if answer.status_code == 200:
                self._document = (found, document)
            return document

    def url_of(self, scope: Scope) -> str:
        """The address of a request at the other backend: the same path and
        query. Raises ``Refusal`` for a path that leaves ``/<name>/``."""
        raw = scope.get("raw_path")
        path = raw.decode("latin-1") if raw else quote(scope["path"])
        path = path.partition("?")[0]
        root = quote(scope.get("root_path", ""))
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        # Decoded whole: an encoded slash joins no dot segments past the check.
        decoded = unquote(path)
        if (
            not path.startswith(f"/{self.name}/")
            or "\\" in decoded
            or any(part in (".", "..") for part in decoded.split("/"))
        ):
            raise Refusal(404, "NotFound", "Not Found")
        query = scope.get("query_string", b"").decode("latin-1")
        return f"{self.to}{path}" + (f"?{query}" if query else "")

    def _passed_back(self, answer: httpx.Response) -> list[tuple[bytes, bytes]]:
        """The headers of an answer that go back, in the bytes they came in."""
        passed: list[tuple[bytes, bytes]] = []
        for name, value in answer.headers.raw:
            name = name.lower()
            if name not in _RESPONSE_HEADERS:
                continue
            if name == b"location":
                value = self._here(value)
            passed.append((name, value))
        return passed

    def _here(self, location: bytes) -> bytes:
        """A ``Location`` at the other backend's address, as a path of this
        backend: both serve the application at the same addresses."""
        try:
            parts = urlsplit(location.decode("latin-1"))
            if not parts.scheme or _origin(parts) != self.origin:
                return location
        except ValueError:
            return location
        # One leading slash: a browser reads two, or a slash and a backslash,
        # as the start of another site's address.
        path = "/" + parts.path.lstrip("/\\")
        here = urlunsplit(("", "", path, parts.query, parts.fragment))
        return here.encode("latin-1")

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
        # In the bytes they came in: a header is passed on, never read.
        headers: list[tuple[bytes, bytes]] = [
            (name, value)
            for name, value in request.scope["headers"]
            if name.lower() in _REQUEST_HEADERS
        ]
        if "accept-encoding" not in request.headers:
            # The answer goes back as its bytes are: ask for no encoding the
            # client did not ask for.
            headers.append((b"accept-encoding", b"identity"))
        headers.append((b"authorization", b"Bearer " + secret.encode("latin-1")))
        body = await request.body()
        asked = self.client.build_request(
            request.method, url, headers=headers, content=body or None
        )
        try:
            answer = await while_connected(
                request,
                _send(
                    self.client,
                    asked,
                    stream=True,
                    again=request.method in REPEATED_METHODS,
                ),
            )
        except httpx.HTTPError as error:
            return self._unreached(error, f"{request.method} {url}").answer()
        if answer is None:  # the client left
            return Response(status_code=499)
        try:
            passed = StreamingResponse(
                _bytes_of(answer), status_code=answer.status_code
            )
            passed.raw_headers = self._passed_back(answer)
        except BaseException:
            await answer.aclose()
            raise
        return passed


def _origin(parts: SplitResult) -> tuple[str, str, int | None]:
    """The scheme, the host and the port of an address, the default port
    included. Raises ``ValueError`` for a port that is no number."""
    scheme = parts.scheme.lower()
    port = parts.port or {"http": 80, "https": 443}.get(scheme)
    return scheme, (parts.hostname or "").lower(), port


def _no_cookies() -> CookieJar:
    """A jar that keeps no cookie: what the other backend sets for one person
    never goes out with the request of another."""
    return CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))


async def _send(
    client: httpx.AsyncClient,
    asked: httpx.Request,
    *,
    stream: bool = False,
    again: bool = True,
) -> httpx.Response:
    """Send ``asked``, and once more when its connection was dropped.

    A kept connection that the other backend closes as the request goes out
    fails before any answer. ``again`` says whether the request is safe to
    repeat.
    """
    try:
        return await client.send(asked, stream=stream)
    except _DROPPED:
        if not again:
            raise
    return await client.send(asked, stream=stream)


async def _bytes_of(answer: httpx.Response) -> AsyncIterator[bytes]:
    """The body of an answer as it arrives, undecoded. The connection is
    released when the body ends, or when the client leaves."""
    try:
        async for chunk in answer.aiter_raw():
            yield chunk
    except httpx.HTTPError as error:
        # The status has gone out. Raised, so the server drops the client's
        # connection: an answer cut short must not end as a whole one does.
        log.warning("an answer of %s was cut short: %r", answer.request.url, error)
        raise
    finally:
        await answer.aclose()


def forwarding_component(
    name: str,
    *,
    roles: RoleTable,
    to: str,
    version: str,
    timeout: float = FORWARD_TIMEOUT_SECONDS,
    check_service_token: ServiceTokenCheck | None = None,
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
    ``check_service_token`` is the application's own check of a service token
    of one of its roles, as its component has it where it is composed. An
    admin creates such a token at this backend too, and it is valid at the
    other one: without the check, this backend creates a token the application
    would refuse.

    ``transport`` and ``clock`` stand in for the network and the time, and are
    for tests alone. A given transport brings its own pool of connections,
    which the component's three clients then share: neither the component's
    limits on connections nor the time it keeps an idle one apply to it.
    """
    if roles.app != name:
        raise ValueError(
            f"the forwarding component {name!r} was given the roles of {roles.app!r}"
        )
    problem = (
        f"{to!r} is not the address of a backend: http or https, a host, and no path"
    )
    try:
        parts = urlsplit(to)
        _origin(parts)  # a port that is no number raises
        httpx.URL(to)
    except (ValueError, httpx.InvalidURL):
        raise ValueError(problem) from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.path.strip("/")
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ValueError(problem)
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
        document=state.document,
        check_service_token=check_service_token,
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
    return forwards(router)
