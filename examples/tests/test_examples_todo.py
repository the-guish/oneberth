# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The to-do example's API, with its own roles.toml, through the stand-in
identity provider. A group of the identity provider gives each role."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from oneberth_access import Access, load_roles
from oneberth_access.testing import StandInIdentityProvider, sign_in
from todo._store import TodoStore
from todo.app import HERE, create_app

PUBLIC_URL = "http://localhost:8010"


class Todo:
    """The application on a store in a temporary directory, and its people."""

    def __init__(self, tmp_path: Path) -> None:
        self.idp = StandInIdentityProvider()
        roles = load_roles(HERE / "roles.toml")
        access = Access(
            self.idp.config(PUBLIC_URL, roles=roles), transport=self.idp.transport
        )
        self.app = create_app(access, TodoStore(tmp_path / "todo.db"))

    def browser(self, subject: str, *groups: str) -> TestClient:
        """A browser of a person signed in with these groups."""
        browser = TestClient(
            self.app, base_url=PUBLIC_URL, headers={"Origin": PUBLIC_URL}
        )
        answer = sign_in(
            browser, self.idp, sub=subject, name=subject.title(), groups=list(groups)
        )
        assert answer.status_code == 303
        return browser


@pytest.fixture
def todo(tmp_path: Path) -> Iterator[Todo]:
    todo = Todo(tmp_path)
    with TestClient(todo.app):  # the lifespan: the store is open
        yield todo


def test_a_user_sees_and_changes_only_their_own_items(todo: Todo) -> None:
    grace = todo.browser("grace", "todo-users")
    alan = todo.browser("alan", "todo-users")
    mine = grace.post("/api/items", json={"description": "write the compiler"})
    theirs = alan.post("/api/items", json={"description": "break the code"})

    assert mine.status_code == 201
    assert grace.get("/api/items").json() == [
        {"id": mine.json()["id"], "description": "write the compiler", "done": False}
    ]
    item = theirs.json()["id"]
    assert grace.put(f"/api/items/{item}/done", json={"done": True}).status_code == 404
    assert grace.delete(f"/api/items/{item}").status_code == 404
    assert alan.get("/api/items").json()[0]["done"] is False

    own = mine.json()["id"]
    assert grace.put(f"/api/items/{own}/done", json={"done": True}).status_code == 200
    assert grace.get("/api/items").json()[0]["done"] is True
    assert grace.delete(f"/api/items/{own}").status_code == 204
    assert grace.get("/api/items").json() == []


def test_a_manager_lists_the_users_and_reads_their_items(todo: Todo) -> None:
    grace = todo.browser("grace", "todo-users")
    grace.post("/api/items", json={"description": "write the compiler"})
    ada = todo.browser("ada", "todo-users", "todo-managers")

    assert ada.get("/api/users").json() == [{"id": "grace", "name": "Grace"}]
    items = ada.get("/api/users/grace/items").json()
    assert [item["description"] for item in items] == ["write the compiler"]


def test_a_user_is_refused_the_routes_of_a_manager(todo: Todo) -> None:
    grace = todo.browser("grace", "todo-users")

    assert grace.get("/api/users").status_code == 403
    assert grace.get("/api/users/alan/items").status_code == 403


def test_a_manager_alone_has_no_list_of_their_own(todo: Todo) -> None:
    manager = todo.browser("ada", "todo-managers")

    assert manager.get("/api/users").status_code == 200
    assert manager.get("/api/items").status_code == 403


def test_nobody_signed_in_gets_401(todo: Todo) -> None:
    nobody = TestClient(todo.app, base_url=PUBLIC_URL)

    for method, path in [
        ("GET", "/api/items"),
        ("POST", "/api/items"),
        ("PUT", "/api/items/1/done"),
        ("DELETE", "/api/items/1"),
        ("GET", "/api/users"),
        ("GET", "/api/users/grace/items"),
        ("POST", "/api/reminders"),
    ]:
        assert nobody.request(method, path).status_code == 401, path
