# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The examples, driven in process: each application alone, and both composed.

Ada is a manager, and Grace and Alan are users, as each start command's
``config`` says. They sign in through the store, as ``oneberth.web.testing``
does it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx

import composed.__main__ as composed_start
import notes.__main__ as notes_start
import todo.__main__ as todo_start
from notes import new_notes_webapp
from oneberth.identity import Identity
from oneberth.identity.memory import MemoryIdentityStore
from oneberth.web import Component, compose_app
from oneberth.web.testing import client_of, running, signed_in
from todo import new_todo_webapp


@asynccontextmanager
async def _backend(
    name: str, start: Any, components: list[Component], interface: Path | None = None
) -> AsyncIterator[Callable[[str], httpx.AsyncClient]]:
    """The backend ``name``, started with the configuration of its start
    command, and what gives a signed-in client."""
    store = MemoryIdentityStore()
    await store.setup()
    composition = compose_app(
        components,
        name=name,
        config=start.config(start.providers()),
        store=store,
        interface=interface,
    )
    clients: dict[str, httpx.AsyncClient] = {}
    async with running(composition):
        try:
            for subject, person in start.PEOPLE.items():
                clients[subject] = client_of(composition)
                identity = Identity(subject, subject, name=person)
                await signed_in(composition, clients[subject], identity)
            yield clients.__getitem__
        finally:
            for client in clients.values():
                await client.aclose()


async def test_a_user_sees_their_own_to_do_list_alone(tmp_path: Path) -> None:
    async with _backend("todo", todo_start, [new_todo_webapp(tmp_path)]) as person:
        grace, alan = person("grace"), person("alan")
        added = await grace.post("/todo/items", json={"description": "write COBOL"})
        assert added.status_code == 201, added.text
        item = added.json()
        assert item == {"id": item["id"], "description": "write COBOL", "done": False}
        await alan.post("/todo/items", json={"description": "break Enigma"})

        assert [i["description"] for i in (await grace.get("/todo/items")).json()] == [
            "write COBOL"
        ]
        assert [i["description"] for i in (await alan.get("/todo/items")).json()] == [
            "break Enigma"
        ]

        # Alan has the permission to write, and no such item.
        path = f"/todo/items/{item['id']}"
        assert (await alan.put(f"{path}/done", json={"done": True})).status_code == 404
        assert (await alan.delete(path)).status_code == 404

        assert (await grace.put(f"{path}/done", json={"done": True})).json() == {
            "done": True
        }
        assert (await grace.get("/todo/items")).json()[0]["done"] is True
        assert (await grace.delete(path)).status_code == 204
        assert (await grace.get("/todo/items")).json() == []


async def test_a_manager_picks_a_user_and_sees_their_to_do_list(
    tmp_path: Path,
) -> None:
    async with _backend("todo", todo_start, [new_todo_webapp(tmp_path)]) as person:
        ada, grace = person("ada"), person("grace")
        await grace.post("/todo/items", json={"description": "write COBOL"})

        session = (await ada.get("/auth/session")).json()
        assert session["roles"] == ["todo/manager", "todo/user"]
        users = (await ada.get("/todo/users")).json()
        assert [user["name"] for user in users] == ["Grace Hopper"]
        items = (await ada.get(f"/todo/users/{users[0]['id']}/items")).json()
        assert [item["description"] for item in items] == ["write COBOL"]
        # A manager is a user too, with a list of their own.
        assert (await ada.get("/todo/items")).json() == []

        # A user picks nobody.
        assert (await grace.get("/auth/session")).json()["roles"] == ["todo/user"]
        assert (await grace.get("/todo/users")).status_code == 403
        refused = await grace.get(f"/todo/users/{users[0]['id']}/items")
        assert refused.status_code == 403


async def test_notes_alone_keep_each_user_to_their_notes(tmp_path: Path) -> None:
    async with _backend("notes", notes_start, [new_notes_webapp(tmp_path)]) as person:
        ada, grace, alan = person("ada"), person("grace"), person("alan")
        added = await alan.post("/notes/notes", json={"content": "machines think"})
        assert added.status_code == 201, added.text
        note = added.json()

        assert (await grace.get("/notes/notes")).json() == []
        assert (await grace.delete(f"/notes/notes/{note['id']}")).status_code == 404
        assert (await grace.get("/notes/users")).status_code == 403

        users = (await ada.get("/notes/users")).json()
        assert [user["name"] for user in users] == ["Alan Turing"]
        notes = (await ada.get(f"/notes/users/{users[0]['id']}/notes")).json()
        assert notes == [{"id": note["id"], "content": "machines think"}]

        assert (await alan.delete(f"/notes/notes/{note['id']}")).status_code == 204
        assert (await ada.get("/notes/users")).json() == []


async def test_composed_serves_both_to_one_user(tmp_path: Path) -> None:
    components = [new_todo_webapp(tmp_path), new_notes_webapp(tmp_path)]
    interface = composed_start.interface(tmp_path / "ui")
    async with _backend("composed", composed_start, components, interface) as person:
        ada, grace = person("ada"), person("grace")
        await grace.post("/todo/items", json={"description": "write COBOL"})
        await grace.post("/notes/notes", json={"content": "a bug is a moth"})

        assert (await ada.get("/auth/session")).json()["roles"] == [
            "notes/manager",
            "notes/user",
            "todo/manager",
            "todo/user",
        ]
        # Grace is one user in both applications.
        (in_todo,) = (await ada.get("/todo/users")).json()
        (in_notes,) = (await ada.get("/notes/users")).json()
        assert in_todo == in_notes
        assert (await ada.get(f"/todo/users/{in_todo['id']}/items")).json()[0][
            "description"
        ] == "write COBOL"
        assert (await ada.get(f"/notes/users/{in_notes['id']}/notes")).json()[0][
            "content"
        ] == "a bug is a moth"

        # The interface holds composed's own page, over each application's.
        page = await grace.get("/ui/main.js")
        assert 'from "./todo.js"' in page.text
        assert 'from "./notes.js"' in page.text
        for file in ("", "shell.js", "lib.js", "page.css", "todo.js", "notes.js"):
            assert (await grace.get(f"/ui/{file}")).status_code == 200, file
