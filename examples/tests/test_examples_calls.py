# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The calls of notes to to-do, with both applications in memory.

Both applications read their own ``oneberth.toml`` and ``roles.toml``, with the
secrets of ``demo.env``. One stand-in identity provider signs people in to
both, and the calls of notes reach to-do through ``httpx2.ASGITransport``.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from notes._store import NotesStore
from notes.app import HERE as NOTES
from notes.app import create_app as create_notes
from notes.remind import REMINDER, remind
from oneberth_access import Access, Config, read_config
from oneberth_access.testing import StandInIdentityProvider, sign_in, transport_to
from todo._store import TodoStore
from todo.app import HERE as TODO
from todo.app import create_app as create_todo

DEMO_ENV = Path(__file__).parents[1] / "demo.env"


def demo_env() -> dict[str, str]:
    lines = DEMO_ENV.read_text().splitlines()
    pairs = (line.split("=", 1) for line in lines if line and not line.startswith("#"))
    return {name: value for name, value in pairs}


def config_of(folder: Path) -> Config:
    """The example's own ``oneberth.toml``, with the secrets of ``demo.env``."""
    with (folder / "oneberth.toml").open("rb") as handle:
        table = tomllib.load(handle)
    return read_config(table, base=folder, environ=demo_env())


class Both:
    """To-do and notes, as their files configure them, on one stand-in."""

    def __init__(self, tmp_path: Path) -> None:
        self.idp = StandInIdentityProvider()
        todo, notes = config_of(TODO), config_of(NOTES)
        self.todo_url, self.notes_url = todo.public_url, notes.public_url
        self.todo = create_todo(
            Access(
                self.idp.config(
                    todo.public_url, roles=todo.roles, callers=todo.callers
                ),
                transport=self.idp.transport,
            ),
            TodoStore(tmp_path / "todo.db"),
        )
        self.notes_access = Access(
            self.idp.config(notes.public_url, roles=notes.roles, calls=notes.calls),
            transport=transport_to(
                {
                    self.idp.issuer: self.idp.transport,
                    notes.calls["todo"].url: httpx2.ASGITransport(self.todo),
                }
            ),
        )
        self.notes = create_notes(self.notes_access, NotesStore(tmp_path / "notes.db"))

    def browser(self, app: str, subject: str, *groups: str) -> TestClient:
        """A browser of a person signed in to ``app``, ``todo`` or ``notes``."""
        url = self.todo_url if app == "todo" else self.notes_url
        browser = TestClient(
            self.todo if app == "todo" else self.notes,
            base_url=url,
            headers={"Origin": url},
        )
        answer = sign_in(
            browser, self.idp, sub=subject, name=subject.title(), groups=list(groups)
        )
        assert answer.status_code == 303
        return browser


@pytest.fixture
def both(tmp_path: Path) -> Iterator[Both]:
    both = Both(tmp_path)
    with TestClient(both.todo), TestClient(both.notes):  # the stores are open
        yield both


def test_the_two_files_hold_one_secret() -> None:
    assert config_of(TODO).callers["notes-app"] == config_of(NOTES).calls["todo"].secret


def test_a_note_becomes_an_item_of_the_same_user(both: Both) -> None:
    grace_notes = both.browser("notes", "grace")
    note = grace_notes.post("/api/notes", json={"content": "a bug is a moth"}).json()

    answer = grace_notes.post(f"/api/notes/{note['id']}/to-do")

    assert answer.status_code == 201
    assert answer.json()["description"] == "a bug is a moth"
    grace_todo = both.browser("todo", "grace", "todo-users")
    items = grace_todo.get("/api/items").json()
    assert [item["description"] for item in items] == ["a bug is a moth"]
    alan_todo = both.browser("todo", "alan", "todo-users")
    assert alan_todo.get("/api/items").json() == []


def test_a_note_of_another_user_is_not_found(both: Both) -> None:
    alan = both.browser("notes", "alan")
    note = alan.post("/api/notes", json={"content": "the imitation game"}).json()
    grace = both.browser("notes", "grace")

    assert grace.post(f"/api/notes/{note['id']}/to-do").status_code == 404


async def test_the_command_reminds_every_user_of_to_do(both: Both) -> None:
    for person in ("grace", "alan"):
        browser = both.browser("todo", person, "todo-users")
        browser.post("/api/items", json={"description": f"the work of {person}"})

    added = await remind(both.notes_access)

    assert added == 2
    for person in ("grace", "alan"):
        browser = both.browser("todo", person, "todo-users")
        items = [item["description"] for item in browser.get("/api/items").json()]
        assert items == [f"the work of {person}", REMINDER]


def test_a_person_cannot_send_the_reminders(both: Both) -> None:
    ada = both.browser("todo", "ada", "todo-users", "todo-managers")

    answer = ada.post("/api/reminders", json={"description": "Review your notes"})

    assert answer.status_code == 403


def test_a_call_of_notes_holds_fewer_permissions_than_a_person(both: Both) -> None:
    secret = demo_env()["NOTES_CALLS_TODO_SECRET"]
    call = TestClient(
        both.todo,
        base_url=both.todo_url,
        headers={"Authorization": f"Bearer {secret}", "Oneberth-User": "grace"},
    )

    added = call.post("/api/items", json={"description": "write the compiler"})

    assert added.status_code == 201
    assert call.get("/api/items").status_code == 403
    item = added.json()["id"]
    assert call.put(f"/api/items/{item}/done", json={"done": True}).status_code == 403
    assert call.delete(f"/api/items/{item}").status_code == 403
