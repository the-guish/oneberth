# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The start command the three examples share.

``start`` composes an example's components and serves them on a loopback
port. It signs people in one of two ways:

- With the demo people, by default. A stand-in OpenID Connect provider runs
  on the next port and asks who you are: Ada, who is a manager, or Grace or
  Alan, who are users. It is ``oneberth.web.testing``'s provider, and no
  password guards it: a real deployment names Google or Okta in its place.
- With ``--local``, in oneberth's local mode. The one person at the machine
  signs in with a ticket and holds every role.

The interface is plain files, with no build. Each backend has its own page
in its ``ui/``, and ``shared-ui/`` holds the library the pages share.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import html
import shutil
from collections.abc import Callable, Generator, Sequence
from pathlib import Path
from urllib.parse import parse_qs, urlencode

import uvicorn
from starlette.responses import HTMLResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from oneberth.config import AppConfig, Config, local_config
from oneberth.identity import GrantEntry, Match, Matcher, Policy
from oneberth.stores import opened_store
from oneberth.web import Component, Composition, Listen, compose_app, run, serve
from oneberth.web.testing import StandInProvider

EXAMPLES = Path(__file__).parent
HOST = "127.0.0.1"

PROVIDER = "people"
PEOPLE: dict[str, dict[str, object]] = {
    "ada": {"name": "Ada Lovelace", "email": "ada@example.com"},
    "grace": {"name": "Grace Hopper", "email": "grace@example.com"},
    "alan": {"name": "Alan Turing", "email": "alan@example.com"},
}
MANAGERS = ("ada",)
"""The subjects that hold each application's ``manager`` role."""


def people_config(
    name: str, components: Sequence[Component], public_url: str, issuer: str
) -> Config:
    """The configuration of the demo people, as a TOML file would give it.

    One allow entry admits everyone of the provider, with each application's
    default role, ``user``. One grant entry per manager adds each
    application's ``manager`` role.
    """
    provider = dataclasses.replace(
        StandInProvider(issuer, provider_id=PROVIDER).config, title="the demo people"
    )
    managing = frozenset(f"{component.name}/manager" for component in components)
    return Config(
        apps={name: AppConfig(name, public_url)},
        providers={PROVIDER: provider},
        policy=Policy(
            allow=(Match(PROVIDER, Matcher.EVERYONE),),
            grants=tuple(
                GrantEntry(Match(PROVIDER, Matcher.SUBJECT, subject), managing)
                for subject in MANAGERS
            ),
        ),
    )


def people_provider(issuer: str) -> ASGIApp:
    """The stand-in provider, with a page that asks who signs in."""
    stand_in = StandInProvider(issuer, provider_id=PROVIDER)

    async def provider(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == "/authorize":
            asked = parse_qs(scope["query_string"].decode())
            chosen = asked.get("as", [""])[0]
            if chosen not in PEOPLE:
                await HTMLResponse(_chooser(asked))(scope, receive, send)
                return
            stand_in.person = {"sub": chosen, "email_verified": True, **PEOPLE[chosen]}
        await stand_in.app(scope, receive, send)

    return provider


def _chooser(asked: dict[str, list[str]]) -> str:
    links = []
    for subject, person in PEOPLE.items():
        query = urlencode({**{k: v[0] for k, v in asked.items()}, "as": subject})
        role = "manager and user" if subject in MANAGERS else "user"
        links.append(
            f'<li><a href="/authorize?{html.escape(query)}">'
            f"{html.escape(str(person['name']))}</a>, {role}</li>"
        )
    return (
        "<!doctype html><meta charset=utf-8><title>Who are you?</title>"
        "<style>body{font:16px system-ui;max-width:30rem;margin:4rem auto}"
        "li{margin:.5rem 0}</style>"
        "<h1>Who are you?</h1><p>The demo people. Nobody asks for a password.</p>"
        f"<ul>{''.join(links)}</ul>"
    )


def interface_of(host: str, apps: Sequence[str], into: Path) -> Path:
    """The interface of the backend ``host``, gathered in ``into``.

    It holds the shared library of ``shared-ui/``, the module of each of ``apps``,
    and the host's own page: its ``index.html`` and its ``main.js``, which
    imports those modules. The host's files come last, over an application's.
    """
    shutil.rmtree(into, ignore_errors=True)
    shutil.copytree(EXAMPLES / "shared-ui", into)
    for folder in (*apps, host):
        shutil.copytree(EXAMPLES / folder / "ui", into, dirs_exist_ok=True)
    return into


class _Quiet(uvicorn.Server):
    """uvicorn's server, which leaves the signals to oneberth's ``serve``."""

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        yield


async def _serve_with_people(app: Composition, provider: ASGIApp, port: int) -> None:
    people = _Quiet(
        uvicorn.Config(
            provider, host=HOST, port=port + 1, log_level="warning", lifespan="off"
        )
    )
    serving = asyncio.create_task(people.serve())
    try:
        await serve(
            app,
            Listen(HOST, port),
            ready=lambda: print(f"open {app.public_url}/ui/", flush=True),
        )
    finally:
        people.should_exit = True
        await serving


def start(
    name: str,
    components: Callable[[Path], list[Component]],
    *,
    port: int,
    argv: Sequence[str] | None = None,
) -> None:
    """Serve the components ``components(data_dir)`` gives, as the backend
    ``name``. Blocks until Ctrl-C."""
    parser = argparse.ArgumentParser(prog=f"python -m {name}")
    parser.add_argument("--port", type=int, default=port)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=EXAMPLES / name / "data",
        help="where the SQLite files go (default: %(default)s)",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="oneberth's local mode: one person, who holds every role",
    )
    args = parser.parse_args(argv)
    data_dir: Path = args.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    apps = components(data_dir)
    interface = interface_of(name, [app.name for app in apps], data_dir / "ui")

    if args.local:
        app = compose_app(
            apps,
            name=name,
            config=local_config(name, port=args.port),
            store=lambda: opened_store(data_dir=data_dir, setup=True),
            interface=interface,
            local=True,
        )
        run(app, Listen(HOST, args.port))
        return
    issuer = f"http://{HOST}:{args.port + 1}"
    app = compose_app(
        apps,
        name=name,
        config=people_config(name, apps, f"http://{HOST}:{args.port}", issuer),
        store=lambda: opened_store(data_dir=data_dir, setup=True),
        interface=interface,
    )
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_serve_with_people(app, people_provider(issuer), args.port))
