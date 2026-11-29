# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The shell's server: its page, and the list of the applications.

The server is static. It asks the applications nothing, and it keeps no
session, no cookie and no roles. The page runs in the browser and asks each
application for its title and its icon.
"""

from __future__ import annotations

from importlib.resources import files

from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from oneberth_access.shell._config import ShellConfig

_PAGE = files("oneberth_access.shell") / "page"
"""The files of the shell's page."""
ASSETS = "/_shell"
"""Where the shell serves its own files. A path of an application is a slug,
which holds no ``_``."""


def policy(config: ShellConfig) -> str:
    """The shell's Content-Security-Policy: its own script and style, and
    frames, images and connections to the applications alone."""
    applications = " ".join(config.applications)
    return "; ".join(
        [
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self'",
            f"connect-src 'self' {applications}",
            f"img-src {applications}",
            f"frame-src {applications}",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        ]
    )


def create_shell(config: ShellConfig) -> Starlette:
    """The shell, as an ASGI application."""
    index = (_PAGE / "index.html").read_bytes()
    script = (_PAGE / "shell.js").read_bytes()
    style = (_PAGE / "shell.css").read_bytes()
    listed = {"applications": list(config.applications)}

    async def page(request: Request) -> Response:
        return Response(index, media_type="text/html")

    async def applications(request: Request) -> Response:
        return JSONResponse(listed)

    async def page_script(request: Request) -> Response:
        return Response(script, media_type="text/javascript")

    async def page_style(request: Request) -> Response:
        return Response(style, media_type="text/css")

    async def missing(request: Request) -> Response:
        return Response("not found", 404, media_type="text/plain")

    return Starlette(
        routes=[
            Route(f"{ASSETS}/applications", applications),
            Route(f"{ASSETS}/shell.js", page_script),
            Route(f"{ASSETS}/shell.css", page_style),
            Route(ASSETS + "/{rest:path}", missing),
            # Any other path is a path of the rail. The page reads it.
            Route("/{path:path}", page),
        ],
        middleware=[Middleware(_Policy, policy=policy(config))],
    )


class _Policy:
    """Plain ASGI: the shell's Content-Security-Policy on every answer."""

    def __init__(self, app: ASGIApp, *, policy: str) -> None:
        self.app = app
        self.policy = policy

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_policy(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["content-security-policy"] = self.policy
            await send(message)

        await self.app(scope, receive, send_with_policy)
