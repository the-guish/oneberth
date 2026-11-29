# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Both applications in one backend: ``python -m composed``, from ``examples/``.

It imports each application's component and gives both to oneberth. Each
keeps its addresses, ``/todo/…`` and ``/notes/…``, its roles and its file.
A person signs in once and is one user in both.

The sign-in is a demo. Each person is a stand-in OpenID Connect provider of
``oneberth.web.testing``, on the next port, and no password guards it. A
deployment names Google or Okta in its configuration instead.
"""

from __future__ import annotations

import dataclasses
import shutil
import threading
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.routing import Mount

import notes
import todo
from oneberth.config import AppConfig, Config
from oneberth.identity import GrantEntry, Match, Matcher, Policy
from oneberth.stores import opened_store
from oneberth.web import Listen, compose_app, run
from oneberth.web.testing import StandInProvider

HERE = Path(__file__).parent
HOST, PORT = "127.0.0.1", 8000
PEOPLE = {"ada": "Ada Lovelace", "grace": "Grace Hopper", "alan": "Alan Turing"}
MANAGERS = ("ada",)


def providers() -> dict[str, StandInProvider]:
    """One provider per person, which signs that person in at once."""
    found = {}
    for subject, name in PEOPLE.items():
        issuer = f"http://{HOST}:{PORT + 1}/{subject}"
        found[subject] = StandInProvider(issuer, provider_id=subject)
        found[subject].person = {"sub": subject, "name": name}
    return found


def config(people: dict[str, StandInProvider]) -> Config:
    """What a TOML file would hold: everyone is a user, and Ada a manager."""
    managing = frozenset({todo.MANAGER, notes.MANAGER})
    return Config(
        apps={"composed": AppConfig("composed", f"http://{HOST}:{PORT}")},
        providers={
            subject: dataclasses.replace(provider.config, title=PEOPLE[subject])
            for subject, provider in people.items()
        },
        policy=Policy(
            allow=tuple(Match(subject, Matcher.EVERYONE) for subject in people),
            grants=tuple(
                GrantEntry(
                    Match(subject, Matcher.EVERYONE),
                    managing,
                )
                for subject in MANAGERS
            ),
        ),
    )


def interface(into: Path) -> Path:
    """The page: the shared library, each application's module, then
    this folder's own files, over an application's."""
    for folder in ("shared-ui", "todo/ui", "notes/ui", "composed/ui"):
        shutil.copytree(HERE.parent / folder, into, dirs_exist_ok=True)
    return into


def main() -> None:
    data = HERE / "data"
    data.mkdir(exist_ok=True)
    people = providers()
    app = compose_app(
        [todo.new_todo_webapp(data), notes.new_notes_webapp(data)],
        name="composed",
        config=config(people),
        store=lambda: opened_store(data_dir=data, setup=True),
        interface=interface(data / "ui"),
    )
    sign_in = Starlette(
        routes=[Mount(f"/{subject}", app=p.app) for subject, p in people.items()]
    )
    threading.Thread(
        target=uvicorn.run,
        args=(sign_in,),
        kwargs={"host": HOST, "port": PORT + 1, "log_level": "warning"},
        daemon=True,
    ).start()
    print(f"open http://{HOST}:{PORT}/ui/", flush=True)
    run(app, Listen(HOST, PORT))


if __name__ == "__main__":
    main()
