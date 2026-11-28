# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The forwarding component, between two composed backends on one memory store.

``manager`` holds the application ``flows``. ``console`` holds an application
of its own, and a forwarding component named ``flows`` whose requests reach
the manager in process. A person signs in at the console alone.

The tests of the version read put a stand-in in the manager's place: its
version changes, and it stops answering.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import resource
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import ASGIApp, Message

from oneberth.config import AppConfig, Config
from oneberth.identity import Clock, IdentityError, Role, RoleTable, system_clock
from oneberth.identity.memory import MemoryIdentityStore
from oneberth.identity.testing import ManualClock
from oneberth.web import (
    Asking,
    Component,
    Composition,
    CompositionError,
    compose_app,
    forwarding_component,
    permit,
    serve,
    while_connected,
)
from oneberth.web._component import receiver_decides
from oneberth.web._forward import FORWARD_LIMITS, KEEPALIVE_SECONDS, REREAD_AFTER
from oneberth.web.testing import (
    bearer,
    client_of,
    config_for,
    running,
    service_token,
    signed_in,
)

CONSOLE_URL = "https://console.example.com"
MANAGER_URL = "https://flows.example.com"
MANAGER_INSIDE = "http://manager.internal:8000"
"""Where the console reaches the manager, off the public entry."""

FLOWS = RoleTable(
    app="flows",
    permissions=frozenset({"flows/runs:read", "flows/runs:start", "flows/runs:purge"}),
    roles=(
        Role(
            "flows/user",
            frozenset({"flows/runs:read", "flows/runs:start"}),
            people=True,
        ),
        Role("flows/reader", frozenset({"flows/runs:read"})),
    ),
    default="flows/user",
)
CONSOLE = RoleTable(
    app="console",
    permissions=frozenset({"console/home:read"}),
    roles=(Role("console/user", frozenset({"console/home:read"}), people=True),),
    default="console/user",
)


MANY = 120
"""More long polls than a client of httpx holds connections by default."""


class RunGoneError(Exception):
    """An error of the manager's application."""


class Manager:
    """The component ``flows``, and what its routes saw."""

    def __init__(self) -> None:
        self.seen: list[dict[str, Any]] = []
        self.poll_started = asyncio.Event()
        self.poll_ended = asyncio.Event()
        self.polling = 0
        self.many_poll = asyncio.Event()
        """Set once ``MANY`` long polls wait at once."""
        self.changed = asyncio.Event()
        self.more = asyncio.Event()
        self.component = Component(
            "flows", FLOWS, self._router(), errors={RunGoneError: 410}, version="1.2"
        )

    def _saw(self, request: Request, principal: Any, body: bytes = b"") -> None:
        self.seen.append(
            {
                "method": request.method,
                "path": request.url.path,
                "query": request.url.query,
                "headers": dict(request.headers),
                "body": body,
                "by": principal.name,
                "bearer": principal.bearer,
            }
        )

    def _router(self) -> APIRouter:
        router = APIRouter()
        reading = permit("flows/runs:read")

        @router.get("/runs/{run}", dependencies=[reading])
        async def run(run: str, request: Request, principal: Asking) -> JSONResponse:
            self._saw(request, principal)
            if run == "gone":
                raise RunGoneError("that run is gone")
            return JSONResponse(
                {"run": run, "by": principal.name},
                headers={
                    "etag": '"v1"',
                    "set-cookie": "flows_pref=dark; Path=/",
                    "x-manager-host": "manager-7",
                },
            )

        @router.post(
            "/runs", status_code=201, dependencies=[permit("flows/runs:start")]
        )
        async def start(request: Request, principal: Asking) -> dict[str, Any]:
            body = await request.body()
            self._saw(request, principal, body)
            return {"started": True}

        @router.delete("/runs/{run}", dependencies=[permit("flows/runs:purge")])
        async def purge(run: str) -> None:
            raise AssertionError("nobody holds flows/runs:purge")

        @router.get("/changes", dependencies=[reading])
        async def changes(request: Request) -> dict[str, bool]:
            self.poll_started.set()
            self.polling += 1
            if self.polling >= MANY:
                self.many_poll.set()
            try:
                changed = await while_connected(request, self.changed.wait())
            finally:
                self.polling -= 1
                self.poll_ended.set()
            return {"changed": bool(changed)}

        @router.get("/events", dependencies=[reading])
        async def events() -> StreamingResponse:
            async def parts() -> AsyncIterator[bytes]:
                yield b"one\n"
                await self.more.wait()
                yield b"two\n"

            return StreamingResponse(parts(), media_type="text/plain")

        return router


def console_component() -> Component:
    router = APIRouter()

    @router.get("/home", dependencies=[permit("console/home:read")])
    async def home() -> dict[str, bool]:
        return {"home": True}

    return Component("console", CONSOLE, router)


class Live(httpx.AsyncBaseTransport):
    """An ASGI application in process, whose answer arrives part by part.

    ``httpx.ASGITransport`` gives an answer once it is whole. This one gives
    the status when the application sends it, and each part of the body as it
    is sent. The application sees the client leave when the answer is closed
    or the request is cancelled.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        scope = {
            "type": "http",
            # Below 2.4, Starlette watches for the client's leaving itself.
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": request.method,
            "scheme": request.url.scheme,
            "path": request.url.path,
            "raw_path": request.url.raw_path.split(b"?")[0],
            "query_string": request.url.query,
            "root_path": "",
            "headers": [(k.lower(), v) for k, v in request.headers.raw],
            "server": (request.url.host, request.url.port),
            "client": ("127.0.0.1", 50000),
        }
        sent: asyncio.Queue[Message | None] = asyncio.Queue()
        gone = asyncio.Event()
        asked = False

        async def receive() -> Message:
            nonlocal asked
            if not asked:
                asked = True
                return {"type": "http.request", "body": body, "more_body": False}
            await gone.wait()
            return {"type": "http.disconnect"}

        async def run() -> None:
            try:
                await self.app(scope, receive, sent.put)
            finally:
                await sent.put(None)

        task = asyncio.create_task(run())

        async def leave() -> None:
            gone.set()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                async with asyncio.timeout(10):
                    await task

        try:
            start = await sent.get()
        except asyncio.CancelledError:
            await asyncio.shield(leave())
            raise
        assert start is not None and start["type"] == "http.response.start"

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                while True:
                    message = await sent.get()
                    if message is None:
                        return
                    if message.get("body"):
                        yield message["body"]
                    if not message.get("more_body"):
                        return

            async def aclose(self) -> None:
                await leave()

        return httpx.Response(
            start["status"], headers=start.get("headers", []), stream=Body()
        )


def config(*, console: str = CONSOLE_URL, flows: str = MANAGER_URL) -> Config:
    """One configuration for both backends, each at an address of its own."""
    return dataclasses.replace(
        config_for("console", "flows"),
        apps={
            "console": AppConfig("console", console),
            "flows": AppConfig("flows", flows),
        },
    )


def compose_console(
    store: MemoryIdentityStore,
    transport: httpx.AsyncBaseTransport | None,
    *,
    to: str = MANAGER_INSIDE,
    version: str = "1.2",
    clock: Clock = system_clock,
    public_url: str = CONSOLE_URL,
) -> Composition:
    forwarded = forwarding_component(
        "flows",
        roles=FLOWS,
        to=to,
        version=version,
        transport=transport,
        clock=clock,
    )
    return compose_app(
        [console_component(), forwarded],
        config=config(console=public_url),
        store=store,
        max_body=4096,
    )


@pytest.fixture
async def memory() -> MemoryIdentityStore:
    store = MemoryIdentityStore()
    await store.setup()
    return store


@pytest.fixture
def manager() -> Manager:
    return Manager()


@dataclasses.dataclass
class Two:
    """Both backends, running on one store, and a client on each."""

    manager: Manager
    behind: Composition
    console: Composition
    client: httpx.AsyncClient
    direct: httpx.AsyncClient
    """A client on the manager itself, at its own address."""


@pytest.fixture
async def two(manager: Manager, memory: MemoryIdentityStore) -> AsyncIterator[Two]:
    behind = compose_app([manager.component], config=config(), store=memory)
    console = compose_console(memory, Live(behind.front))
    async with (
        running(behind) as direct,
        running(console),
        httpx.AsyncClient(
            transport=Live(console.front),
            base_url=CONSOLE_URL,
            headers={"origin": CONSOLE_URL},
        ) as client,
    ):
        yield Two(manager, behind, console, client, direct)


# A person's request, forwarded.


async def test_a_session_of_the_console_is_accepted_by_the_manager(two: Two) -> None:
    secret = await signed_in(two.console, two.client)

    answer = await two.client.get(
        "/flows/runs/7?state=open&state=held",
        headers={"accept-language": "pt", "x-console-debug": "1"},
    )

    assert (answer.status_code, answer.json()) == (
        200,
        {"run": "7", "by": "Ada Lovelace"},
    )
    (seen,) = two.manager.seen
    assert (seen["method"], seen["path"], seen["query"]) == (
        "GET",
        "/flows/runs/7",
        "state=open&state=held",
    )
    # The session arrives as a bearer: it mints and removes nothing there.
    assert seen["headers"]["authorization"] == f"Bearer {secret}"
    assert (seen["by"], seen["bearer"]) == ("Ada Lovelace", True)


async def test_a_bearer_of_the_console_is_passed_on(two: Two) -> None:
    token = await service_token(two.console, "flows/reader", name="reports")

    answer = await two.client.get("/flows/runs/7", headers=bearer(token))

    assert (answer.status_code, answer.json()["by"]) == (200, "reports")


async def test_the_method_and_the_body_are_passed_on(two: Two) -> None:
    await signed_in(two.console, two.client)

    answer = await two.client.post("/flows/runs", json={"flow": "review"})

    assert (answer.status_code, answer.json()) == (201, {"started": True})
    (seen,) = two.manager.seen
    assert (seen["method"], seen["body"]) == ("POST", b'{"flow":"review"}')
    assert seen["headers"]["content-type"] == "application/json"


async def test_a_cookie_and_the_other_headers_are_dropped_on_the_way(two: Two) -> None:
    await signed_in(two.console, two.client)
    two.client.cookies.set("theme", "dark")

    await two.client.get(
        "/flows/runs/7",
        headers={
            "accept": "application/json",
            "accept-language": "pt",
            "if-none-match": '"v0"',
            "x-console-debug": "1",
            "x-forwarded-for": "203.0.113.9",
            "user-agent": "a browser",
        },
    )

    (seen,) = two.manager.seen
    # The host, the connection and the client's name are the component's own.
    assert seen["headers"].pop("host") == "manager.internal:8000"
    assert seen["headers"].pop("connection") == "keep-alive"
    assert seen["headers"].pop("user-agent").startswith("python-httpx/")
    passed = seen["headers"] | {"authorization": "…"}
    assert passed == {
        "accept": "application/json",
        "accept-encoding": two.client.headers["accept-encoding"],
        "accept-language": "pt",
        "if-none-match": '"v0"',
        "authorization": "…",
    }


async def test_a_cookie_and_the_other_headers_are_dropped_on_the_way_back(
    two: Two,
) -> None:
    await signed_in(two.console, two.client)

    answer = await two.client.get("/flows/runs/7")
    again = await two.client.get("/flows/runs/7")

    assert answer.headers["etag"] == '"v1"'
    assert answer.headers["content-type"] == "application/json"
    assert "set-cookie" not in answer.headers
    assert "x-manager-host" not in answer.headers
    # The console's own headers are on the answer, as on any other.
    assert answer.headers["x-content-type-options"] == "nosniff"
    # What the manager set for one request goes out with no other.
    assert again.status_code == 200
    assert all("cookie" not in seen["headers"] for seen in two.manager.seen)


async def test_a_refused_permission_is_passed_back_unchanged(two: Two) -> None:
    secret = await signed_in(two.console, two.client)

    answer = await two.client.delete("/flows/runs/7")
    asked_directly = await two.direct.delete("/flows/runs/7", headers=bearer(secret))

    assert answer.status_code == asked_directly.status_code == 403
    assert answer.content == asked_directly.content
    assert answer.json()["error"] == "Forbidden"
    assert "flows/runs:purge" in answer.json()["detail"]


async def test_an_error_of_the_application_is_passed_back_unchanged(two: Two) -> None:
    await signed_in(two.console, two.client)

    answer = await two.client.get("/flows/runs/gone")

    assert (answer.status_code, answer.json()) == (
        410,
        {"error": "RunGoneError", "detail": "that run is gone"},
    )


async def test_the_document_of_the_application_is_the_managers(two: Two) -> None:
    # Nobody is signed in: a document asks for no principal, here as there.
    answer = await two.client.get("/flows/openapi.json")
    own = await two.client.get("/console/openapi.json")
    asked_directly = await two.direct.get("/flows/openapi.json")

    assert (answer.status_code, own.status_code) == (200, 200)
    assert answer.json() == asked_directly.json()
    assert "/flows/runs/{run}" in answer.json()["paths"]
    assert two.manager.seen == []


async def test_a_redirect_of_the_manager_stays_at_the_console(two: Two) -> None:
    await signed_in(two.console, two.client)

    answer = await two.client.get("/flows/runs/7/?state=open")

    # The manager redirects to its own address, the one the console knows.
    assert (answer.status_code, answer.headers["location"]) == (
        307,
        "/flows/runs/7?state=open",
    )


# The console's own checks come first.


async def test_nobody_signed_in_is_refused_before_the_manager_is_asked(
    two: Two,
) -> None:
    answer = await two.client.get("/flows/runs/7")
    unknown = await two.client.get("/flows/runs/7", headers=bearer("ob_pat_unknown"))

    assert (answer.status_code, answer.json()["error"]) == (401, "Unauthorized")
    assert unknown.status_code == 401
    assert two.manager.seen == []


async def test_a_write_with_the_cookie_comes_from_the_consoles_origin(two: Two) -> None:
    await signed_in(two.console, two.client)

    elsewhere = await two.client.post(
        "/flows/runs", json={}, headers={"origin": "https://elsewhere.example.com"}
    )
    # The manager's own address is another origin too.
    from_manager = await two.client.post(
        "/flows/runs", json={}, headers={"origin": MANAGER_URL}
    )
    cross_site = await two.client.post(
        "/flows/runs", json={}, headers={"sec-fetch-site": "cross-site"}
    )
    as_text = await two.client.post(
        "/flows/runs", content=b"{}", headers={"content-type": "text/plain"}
    )
    too_large = await two.client.post("/flows/runs", json={"flow": "x" * 5000})

    assert (elsewhere.status_code, elsewhere.json()["error"]) == (403, "CrossOrigin")
    assert (from_manager.status_code, from_manager.json()["error"]) == (
        403,
        "CrossOrigin",
    )
    assert (cross_site.status_code, cross_site.json()["error"]) == (403, "CrossSite")
    assert as_text.status_code == 415
    assert too_large.status_code == 413
    assert two.manager.seen == []

    from_console = await two.client.post("/flows/runs", json={})

    assert from_console.status_code == 201


async def test_a_bearer_and_a_cookie_together_are_refused(two: Two) -> None:
    secret = await signed_in(two.console, two.client)

    answer = await two.client.get("/flows/runs/7", headers=bearer(secret))

    assert (answer.status_code, answer.json()["error"]) == (400, "TwoCredentials")
    assert two.manager.seen == []


async def test_a_path_does_not_leave_the_application(two: Two) -> None:
    await signed_in(two.console, two.client)

    answers = [
        await two.client.get(path)
        for path in (
            "/flows/%2e%2e/auth/session",
            "/flows/runs/%2E%2E/%2E%2E/%2E%2E/auth/session",
            "/flows/./runs/%2e",
            # An encoded slash joins dot segments into one segment.
            "/flows/..%2f..%2fauth/session",
            "/flows/runs%2F..%2F..%2Fauth",
            "/flows/runs/..%5c..%5cauth",
        )
    ]

    assert {answer.status_code for answer in answers} == {404}
    assert two.manager.seen == []


async def test_the_worker_listener_does_not_forward(two: Two) -> None:
    token = await service_token(two.console, "flows/reader")
    async with client_of(two.console, worker=True) as worker:
        answer = await worker.get("/flows/runs/7", headers=bearer(token))

    assert answer.status_code == 404
    assert two.manager.seen == []


# A long poll, and a stream.


async def test_a_long_poll_is_answered_when_the_manager_answers(two: Two) -> None:
    await signed_in(two.console, two.client)

    poll = asyncio.create_task(two.client.get("/flows/changes"))
    async with asyncio.timeout(10):
        await two.manager.poll_started.wait()
    assert not poll.done()
    two.manager.changed.set()
    async with asyncio.timeout(10):
        answer = await poll

    assert (answer.status_code, answer.json()) == (200, {"changed": True})


async def test_a_long_poll_ends_at_the_manager_when_the_client_leaves(two: Two) -> None:
    await signed_in(two.console, two.client)

    poll = asyncio.create_task(two.client.get("/flows/changes"))
    async with asyncio.timeout(10):
        await two.manager.poll_started.wait()
    poll.cancel()  # the client leaves
    async with asyncio.timeout(10):
        await two.manager.poll_ended.wait()


async def test_an_answer_goes_back_as_it_arrives(two: Two) -> None:
    await signed_in(two.console, two.client)

    async with asyncio.timeout(10):
        async with two.client.stream("GET", "/flows/events") as answer:
            parts = answer.aiter_raw()
            first = await anext(parts)
            # The manager has not sent the rest yet.
            two.manager.more.set()
            rest = b"".join([part async for part in parts])

    assert (answer.status_code, first, rest) == (200, b"one\n", b"two\n")
    assert answer.headers["content-type"].startswith("text/plain")


# One version.


async def test_the_health_states_the_versions_and_the_forwarding(two: Two) -> None:
    behind = await two.direct.get("/health")
    console = await two.client.get("/health")

    assert behind.json()["versions"] == {"flows": "1.2"}
    assert (console.status_code, console.json()) == (
        200,
        {
            "status": "ok",
            "components": {"flows": "ok"},
            "versions": {"console": "0", "flows": "1.2"},
        },
    )


async def test_another_version_is_answered_503_and_the_rest_works(
    manager: Manager, memory: MemoryIdentityStore
) -> None:
    behind = compose_app([manager.component], config=config(), store=memory)
    console = compose_console(memory, Live(behind.front), version="1.3")
    async with running(behind), running(console) as client:
        nobody = await client.get("/flows/runs/7")
        await signed_in(console, client)
        answer = await client.get("/flows/runs/7")
        write = await client.post("/flows/runs", json={})
        home = await client.get("/console/home")
        session = await client.get("/auth/session")
        health = await client.get("/health")

    assert nobody.status_code == 401
    assert (answer.status_code, answer.json()) == (
        503,
        {
            "error": "VersionMismatch",
            "detail": "this backend is built for flows 1.3, and the flows "
            "backend runs 1.2",
            "expected": "1.3",
            "found": "1.2",
        },
    )
    assert write.status_code == 503
    assert manager.seen == []
    assert (home.status_code, session.status_code) == (200, 200)
    assert session.json()["principal"] is not None
    assert (health.status_code, health.json()["components"]) == (
        503,
        {"flows": "failing"},
    )


class StandIn:
    """What stands in the manager's place: its ``/health``, and one answer."""

    def __init__(self) -> None:
        self.version: Any = "1.2"
        self.health: Callable[[], httpx.Response] | None = None
        self.fails: list[Exception] = []
        """What the next requests fail with, one each."""
        self.answer: Callable[[httpx.Request], httpx.Response] | None = None
        self.read = 0
        self.reading = asyncio.Event()
        self.hold: asyncio.Event | None = None
        """What a read of the version waits for."""
        self.asked: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        async def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/health":
                self.read += 1
                self.reading.set()
                if self.hold is not None:
                    await self.hold.wait()
                if self.fails:
                    raise self.fails.pop(0)
                if self.health is not None:
                    return self.health()
                return httpx.Response(200, json={"versions": {"flows": self.version}})
            self.asked.append(request)
            if self.fails:
                raise self.fails.pop(0)
            if self.answer is not None:
                return self.answer(request)
            # A body still to be read, as one from the network is.
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                stream=_Whole(b'{"ok":true}'),
            )

        return httpx.MockTransport(answer)

    def forwarded(self) -> None:
        """From here on, the version is the expected one, and known to be."""
        self.version = "1.2"


class _Whole(httpx.AsyncByteStream):
    def __init__(self, body: bytes) -> None:
        self.body = body

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.body


@pytest.fixture
async def stood_in(
    memory: MemoryIdentityStore,
) -> AsyncIterator[tuple[StandIn, ManualClock, httpx.AsyncClient]]:
    stand_in, clock = StandIn(), ManualClock()
    stand_in.version = "1.1"
    console = compose_console(memory, stand_in.transport(), clock=clock)
    async with running(console) as client:
        await signed_in(console, client)
        yield stand_in, clock, client


async def test_the_version_is_read_at_the_start_and_at_each_health_check(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    assert stand_in.read == 1

    before = await client.get("/flows/runs/7")
    stand_in.version = "1.2"  # the manager is updated
    health = await client.get("/health")
    after = await client.get("/flows/runs/7")

    assert (before.status_code, before.json()["found"]) == (503, "1.1")
    assert (health.status_code, stand_in.read) == (200, 2)
    assert (after.status_code, after.json()) == (200, {"ok": True})
    assert stand_in.read == 2  # a forwarded request reads nothing


async def test_a_refused_request_reads_the_version_again_after_a_while(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, clock, client = stood_in
    stand_in.version = "1.2"

    soon = await client.get("/flows/runs/7")
    clock.advance(REREAD_AFTER)
    later = await client.get("/flows/runs/7")

    assert (soon.status_code, later.status_code) == (503, 200)
    assert stand_in.read == 2


async def test_a_manager_whose_version_cannot_be_read_is_answered_503(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, clock, client = stood_in

    def unreachable() -> httpx.Response:
        raise httpx.ConnectError("no route to manager.internal")

    details = []
    for health in (
        unreachable,
        lambda: httpx.Response(502, text="<html>bad gateway</html>"),
        lambda: httpx.Response(200, json={"status": "ok", "components": {}}),
        lambda: httpx.Response(200, json={"versions": {"other": "1.2"}}),
    ):
        stand_in.health = health
        clock.advance(REREAD_AFTER)
        answer = await client.get("/flows/runs/7")
        assert (answer.status_code, answer.json()["error"]) == (503, "Unavailable")
        assert (answer.json()["expected"], answer.json()["found"]) == ("1.2", None)
        details.append(answer.json()["detail"].partition(": ")[2])
    home = await client.get("/console/home")

    assert details == [
        "it does not answer",
        "its /health states no versions",
        "its /health states no versions",
        "its /health states no version of flows",
    ]
    assert "manager.internal" not in "".join(details)
    assert home.status_code == 200
    assert stand_in.asked == []


async def test_a_failing_manager_still_states_its_version(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, clock, client = stood_in
    stand_in.health = lambda: httpx.Response(
        503, json={"status": "failing", "versions": {"flows": "1.2"}}
    )
    clock.advance(REREAD_AFTER)

    answer = await client.get("/flows/runs/7")

    assert answer.status_code == 200


async def test_a_manager_that_does_not_answer_a_request_is_a_gateway_error(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.version = "1.2"
    await client.get("/health")

    stand_in.fails = [httpx.ReadTimeout("no answer")]
    late = await client.get("/flows/runs/7")
    stand_in.fails = [httpx.ConnectError("no route to manager.internal")]
    away = await client.get("/flows/runs/7")

    assert (late.status_code, late.json()["error"]) == (504, "GatewayTimeout")
    assert (away.status_code, away.json()["error"]) == (502, "BadGateway")
    assert "manager.internal" not in away.text


async def test_the_address_at_the_manager_is_the_same_path_and_query(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.version = "1.2"
    await client.get("/health")

    await client.get("/flows/queues/a%2Fb/runs?q=caf%C3%A9&empty=")
    await client.get("/flows/")

    assert [str(request.url) for request in stand_in.asked] == [
        f"{MANAGER_INSIDE}/flows/queues/a%2Fb/runs?q=caf%C3%A9&empty=",
        f"{MANAGER_INSIDE}/flows/",
    ]
    assert stand_in.asked[0].headers["host"] == "manager.internal:8000"


async def test_requests_that_wait_for_one_read_of_the_version_read_nothing(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, clock, client = stood_in
    clock.advance(REREAD_AFTER)
    stand_in.reading.clear()
    stand_in.hold = asyncio.Event()

    asked = [asyncio.create_task(client.get("/flows/runs/7")) for _ in range(20)]
    async with asyncio.timeout(10):
        await stand_in.reading.wait()
        for _ in range(50):  # every request reaches the read in flight
            await asyncio.sleep(0)
        stand_in.hold.set()
        answers = await asyncio.gather(*asked)

    assert {answer.status_code for answer in answers} == {503}
    assert stand_in.read == 2  # the one at the start, and one for the twenty


async def test_a_dropped_connection_is_tried_once_more_for_a_read_alone(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    dropped = httpx.RemoteProtocolError("Server disconnected")
    stand_in.fails = [dropped]
    health = await client.get("/health")  # the read of the version, too

    stand_in.fails = [dropped]
    read = await client.get("/flows/runs/7")
    stand_in.fails = [dropped]
    write = await client.post("/flows/runs", json={})
    stand_in.fails = [dropped, dropped]
    twice = await client.get("/flows/runs/7")

    assert (health.status_code, stand_in.read) == (200, 3)
    assert (read.status_code, write.status_code, twice.status_code) == (200, 502, 502)
    assert [request.method for request in stand_in.asked] == [
        "GET",
        "GET",
        "POST",
        "GET",
        "GET",
    ]


def test_an_idle_connection_is_kept_for_less_than_a_backend_keeps_it() -> None:
    receiver = uvicorn.Config(app=lambda *_: None).timeout_keep_alive

    assert 0 < KEEPALIVE_SECONDS < receiver
    assert FORWARD_LIMITS.keepalive_expiry == KEEPALIVE_SECONDS
    # A long poll holds a connection: their number has no limit of httpx's.
    assert FORWARD_LIMITS.max_connections is None


class _Cut(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"runs": [1, 2, '
        raise httpx.ReadError("connection reset")


async def test_an_answer_cut_short_does_not_end_as_a_whole_one(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    await client.get("/health")
    stand_in.answer = lambda _: httpx.Response(200, stream=_Cut())

    # The server drops the connection; in process, its error reaches the test.
    with pytest.raises(httpx.ReadError):
        await client.get("/flows/runs")


class _Closing(httpx.AsyncByteStream):
    def __init__(self, closed: list[bool]) -> None:
        self.closed = closed

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"%PDF"

    async def aclose(self) -> None:
        self.closed.append(True)


async def test_headers_go_both_ways_in_the_bytes_they_came_in(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    await client.get("/health")
    closed: list[bool] = []
    name = 'attachment; filename="résumé — final.pdf"'.encode()
    stand_in.answer = lambda _: httpx.Response(
        200, headers=[(b"content-disposition", name)], stream=_Closing(closed)
    )

    answer = await client.get(
        "/flows/runs/7/file", headers=[(b"accept-language", "pt-BR, é".encode())]
    )

    assert (answer.status_code, answer.content) == (200, b"%PDF")
    assert dict(answer.headers.raw)[b"content-disposition"] == name
    assert dict(stand_in.asked[0].headers.raw)[b"accept-language"] == (
        "pt-BR, é".encode()
    )
    assert closed == [True]


async def test_a_page_of_the_manager_keeps_the_headers_it_set(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    await client.get("/health")
    policy = "default-src 'self'; frame-ancestors 'self'"
    stand_in.answer = lambda _: httpx.Response(
        200,
        headers={
            "content-type": "text/html",
            "content-security-policy": policy,
            "x-frame-options": "SAMEORIGIN",
            "link": "</flows/view/2>; rel=next",
        },
        stream=_Whole(b"<p>a view</p>"),
    )

    answer = await client.get("/flows/view")

    assert answer.headers["content-security-policy"] == policy
    assert answer.headers["x-frame-options"] == "SAMEORIGIN"
    assert answer.headers["link"] == "</flows/view/2>; rel=next"
    # What the manager did not set is the console's.
    assert answer.headers["referrer-policy"] == "same-origin"


@pytest.mark.parametrize(
    ("location", "passed"),
    [
        (f"{MANAGER_INSIDE}/flows/runs/7?a=1#top", "/flows/runs/7?a=1#top"),
        ("HTTP://Manager.Internal:8000", "/"),
        # A path of the manager that a browser would read as another site.
        (f"{MANAGER_INSIDE}//elsewhere.example.com/x", "/elsewhere.example.com/x"),
        (f"{MANAGER_INSIDE}/\\elsewhere.example.com", "/elsewhere.example.com"),
        (
            f"{MANAGER_INSIDE}///\\/elsewhere.example.com?a=1",
            "/elsewhere.example.com?a=1",
        ),
        ("/flows/runs/7", "/flows/runs/7"),
        ("runs/7", "runs/7"),
        (
            "http://manager.internal/flows/runs/7",
            "http://manager.internal/flows/runs/7",
        ),
        ("https://elsewhere.example.com/x", "https://elsewhere.example.com/x"),
    ],
)
async def test_a_location_at_the_managers_address_becomes_a_path(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
    location: str,
    passed: str,
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    await client.get("/health")
    stand_in.answer = lambda _: httpx.Response(
        303, headers={"location": location}, stream=_Whole(b"")
    )

    answer = await client.post("/flows/runs", json={})

    assert (answer.status_code, answer.headers["location"]) == (303, passed)


async def test_health_checks_at_one_time_cost_one_read_of_the_version(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    stand_in.reading.clear()
    stand_in.hold = asyncio.Event()

    asked = [asyncio.create_task(client.get("/health")) for _ in range(30)]
    async with asyncio.timeout(10):
        await stand_in.reading.wait()
        for _ in range(50):  # every check reaches the read in flight
            await asyncio.sleep(0)
        stand_in.hold.set()
        answers = await asyncio.gather(*asked)
    stand_in.hold = None
    later = await client.get("/health")

    assert {answer.status_code for answer in answers} == {200}
    assert later.status_code == 200
    # The one at the start, one for the thirty, and one for the check after.
    assert stand_in.read == 3


async def test_the_document_is_read_once_for_a_version(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    await client.get("/health")
    client.cookies.clear()  # nobody is signed in

    answers = await asyncio.gather(
        *[client.get("/flows/openapi.json") for _ in range(10)]
    )
    read_before = stand_in.read
    again = await client.get("/flows/openapi.json")

    assert {answer.status_code for answer in [*answers, again]} == {200}
    assert len(stand_in.asked) == 1
    assert stand_in.read == read_before  # and the version is not read for it

    stand_in.version = "1.3"  # the manager is updated, and so is this backend
    await client.get("/health")
    stand_in.version = "1.2"
    await client.get("/health")

    assert (await client.get("/flows/openapi.json")).status_code == 200
    assert len(stand_in.asked) == 1  # the version found is the one it was read for


async def test_a_document_that_was_not_read_is_asked_for_again(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    stand_in.forwarded()
    await client.get("/health")
    stand_in.answer = lambda _: httpx.Response(500, json={"error": "InternalError"})

    failed = await client.get("/flows/openapi.json")
    stand_in.answer = None
    read = await client.get("/flows/openapi.json")

    assert (failed.status_code, read.status_code) == (500, 200)
    assert len(stand_in.asked) == 2


async def test_the_document_is_unavailable_before_the_start_and_after_the_stop(
    memory: MemoryIdentityStore,
) -> None:
    console = compose_console(memory, StandIn().transport())
    async with client_of(console) as client:
        before = await client.get("/flows/openapi.json")
        own = await client.get("/console/openapi.json")
        async with console.lifespan():
            during = await client.get("/flows/openapi.json")
        after = await client.get("/flows/openapi.json")

    assert (before.status_code, before.json()["error"]) == (503, "Unavailable")
    assert (own.status_code, during.status_code) == (200, 200)
    assert (after.status_code, after.json()["error"]) == (503, "Unavailable")


async def test_the_document_is_refused_like_the_rest_while_the_versions_differ(
    stood_in: tuple[StandIn, ManualClock, httpx.AsyncClient],
) -> None:
    stand_in, _, client = stood_in
    client.cookies.clear()  # nobody is signed in

    differ = await client.get("/flows/openapi.json")
    stand_in.forwarded()
    await client.get("/health")
    stand_in.fails = [httpx.ConnectError("no route")]
    away = await client.get("/flows/openapi.json")
    forwarded = await client.get("/flows/openapi.json")

    assert (differ.status_code, differ.json()["found"]) == (503, "1.1")
    assert (away.status_code, away.json()["error"]) == (502, "BadGateway")
    assert (forwarded.status_code, forwarded.json()) == (200, {"ok": True})
    assert "authorization" not in stand_in.asked[-1].headers


# What a host may compose.


def test_the_component_takes_the_roles_of_its_own_application() -> None:
    with pytest.raises(ValueError, match="the roles of 'console'"):
        forwarding_component("flows", roles=CONSOLE, to=MANAGER_INSIDE, version="1")


@pytest.mark.parametrize(
    "to",
    [
        "manager:8000",
        "ftp://manager",
        "http://manager:8000/flows",
        "http://manager:8000?x=1",
        "http://user:secret@manager:8000",
        "http://manager:80a0",
        "http://manager:99999",
    ],
)
def test_the_other_backend_is_named_by_its_address_alone(to: str) -> None:
    with pytest.raises(ValueError, match="not the address of a backend"):
        forwarding_component("flows", roles=FLOWS, to=to, version="1")


def test_the_timeout_is_above_zero() -> None:
    with pytest.raises(ValueError, match="timeout"):
        forwarding_component(
            "flows", roles=FLOWS, to=MANAGER_INSIDE, version="1", timeout=0
        )


async def test_an_applications_route_still_declares_a_permission(
    memory: MemoryIdentityStore,
) -> None:
    router = APIRouter()

    @router.get("/{path:path}")
    async def everything(principal: Asking) -> None: ...

    with pytest.raises(CompositionError, match="declares no permission"):
        compose_app(
            [Component("console", CONSOLE, router)], config=config(), store=memory
        )


async def test_an_application_cannot_leave_its_permission_to_a_receiver(
    memory: MemoryIdentityStore,
) -> None:
    router = APIRouter()

    @router.get("/admin", dependencies=[Depends(receiver_decides)])
    async def admin() -> None: ...

    with pytest.raises(CompositionError, match="declares no permission"):
        compose_app(
            [Component("console", CONSOLE, router)], config=config(), store=memory
        )


async def test_the_applications_check_of_a_service_token_holds_at_the_console(
    memory: MemoryIdentityStore,
) -> None:
    async def check(role: str, resource: str | None) -> str | None:
        return "flows has no reader today" if role == "flows/reader" else None

    forwarded = forwarding_component(
        "flows",
        roles=FLOWS,
        to=MANAGER_INSIDE,
        version="1.2",
        check_service_token=check,
        transport=StandIn().transport(),
    )
    console = compose_app(
        [console_component(), forwarded], config=config(), store=memory
    )
    async with running(console):
        with pytest.raises(IdentityError, match="flows has no reader today"):
            await service_token(console, "flows/reader")


async def test_the_people_of_the_console_hold_the_roles_of_the_application(
    two: Two,
) -> None:
    await signed_in(two.console, two.client)

    session = await two.client.get("/auth/session")

    assert {"console/user", "flows/user"} <= set(session.json()["roles"])


def test_the_reread_is_shorter_than_a_minute() -> None:
    assert timedelta(0) < REREAD_AFTER < timedelta(minutes=1)


# Over the network: what the transport adds.


@asynccontextmanager
async def served(composition: Composition) -> AsyncIterator[str]:
    """``composition`` on uvicorn, on a loopback port of its own, for the block."""
    listening = socket.create_server(("127.0.0.1", 0))
    ready = asyncio.Event()
    stop = asyncio.Event()
    task = asyncio.create_task(
        serve(
            composition,
            listening,
            None,
            ready=ready.set,
            log_level="warning",
            grace_seconds=2,
            stop=stop,
        )
    )
    waiting = asyncio.create_task(ready.wait())
    try:
        async with asyncio.timeout(20):
            await asyncio.wait({task, waiting}, return_when="FIRST_COMPLETED")
        # The server ended before it was ready: with its error, if it has one.
        assert ready.is_set(), task.exception() if task.done() else "not ready"
        yield f"http://127.0.0.1:{listening.getsockname()[1]}"
    finally:
        stop.set()
        waiting.cancel()
        try:
            async with asyncio.timeout(20):
                await task
        finally:
            task.cancel()
            listening.close()


def room_for_files(needed: int) -> bool:
    """Whether this process may open ``needed`` files, once its soft limit is
    raised as far as its hard limit lets it."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < needed:
        wanted = needed if hard == resource.RLIM_INFINITY else min(needed, hard)
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    return soft == resource.RLIM_INFINITY or soft >= needed


async def test_two_backends_on_the_network_forward_a_stream_and_a_long_poll(
    manager: Manager, memory: MemoryIdentityStore
) -> None:
    behind = compose_app([manager.component], config=config(), store=memory)
    async with served(behind) as inside:
        console = compose_console(memory, None, to=inside)
        async with served(console) as front:
            token = await service_token(console, "flows/reader")
            async with (
                httpx.AsyncClient(
                    base_url=front,
                    headers=bearer(token),
                    limits=httpx.Limits(max_connections=None),
                    timeout=20,
                ) as client,
                asyncio.timeout(20),
            ):
                run = await client.get("/flows/runs/7?state=open")
                head = await client.head("/flows/runs/7")
                refused = await client.delete("/flows/runs/7")
                async with client.stream("GET", "/flows/events") as events:
                    parts = events.aiter_raw()
                    first = await anext(parts)
                    manager.more.set()
                    rest = b"".join([part async for part in parts])
                poll = asyncio.create_task(client.get("/flows/changes"))
                await manager.poll_started.wait()
                poll.cancel()  # the client leaves
                await manager.poll_ended.wait()
                # More long polls than httpx holds connections by default: the
                # rest is forwarded, and the version is read, all the same.
                # Each holds four sockets in this one process, which may be
                # allowed fewer files than that: 256 by default on macOS.
                many = MANY if room_for_files(4 * MANY + 100) else 0
                polls = [
                    asyncio.create_task(client.get("/flows/changes"))
                    for _ in range(many)
                ]
                if many:
                    await manager.many_poll.wait()
                health = await client.get("/health")
                beside = await client.get("/flows/runs/8")
                manager.changed.set()
                polled = await asyncio.gather(*polls)

    assert (run.status_code, run.json()) == (
        200,
        {"run": "7", "by": manager.seen[0]["by"]},
    )
    assert manager.seen[0]["query"] == "state=open"
    assert "set-cookie" not in run.headers
    # The manager answers no HEAD, and its refusal comes back as it is.
    assert (head.status_code, head.content) == (405, b"")
    assert (refused.status_code, refused.json()["error"]) == (403, "Forbidden")
    assert (first, rest) == (b"one\n", b"two\n")
    assert (health.status_code, health.json()["components"]) == (
        200,
        {"flows": "ok"},
    )
    assert beside.status_code == 200
    assert {answer.status_code for answer in polled} <= {200}
