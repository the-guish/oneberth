# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The notes example's API, with its own roles.toml, through the stand-in
identity provider. Every signed-in person is a user, and a group gives the
manager's role."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from notes._store import NotesStore
from notes.app import HERE, create_app
from oneberth_access import Access, load_roles
from oneberth_access.testing import StandInIdentityProvider, sign_in

PUBLIC_URL = "http://localhost:8020"


class Notes:
    """The application on a store in a temporary directory, and its people."""

    def __init__(self, tmp_path: Path) -> None:
        self.idp = StandInIdentityProvider()
        roles = load_roles(HERE / "roles.toml")
        access = Access(
            self.idp.config(PUBLIC_URL, roles=roles), transport=self.idp.transport
        )
        self.app = create_app(access, NotesStore(tmp_path / "notes.db"))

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
def notes(tmp_path: Path) -> Iterator[Notes]:
    notes = Notes(tmp_path)
    with TestClient(notes.app):  # the lifespan: the store is open
        yield notes


def test_a_user_needs_no_group(notes: Notes) -> None:
    grace = notes.browser("grace")

    session = grace.get("/auth/session").json()["principal"]
    assert session["roles"] == ["user"]
    assert session["permissions"] == ["own:read", "own:write"]


def test_a_user_sees_and_changes_only_their_own_notes(notes: Notes) -> None:
    grace = notes.browser("grace")
    alan = notes.browser("alan")
    mine = grace.post("/api/notes", json={"content": "COBOL, first draft"})
    theirs = alan.post("/api/notes", json={"content": "the imitation game"})

    assert mine.status_code == 201
    assert grace.get("/api/notes").json() == [
        {"id": mine.json()["id"], "content": "COBOL, first draft"}
    ]
    assert grace.delete(f"/api/notes/{theirs.json()['id']}").status_code == 404
    assert len(alan.get("/api/notes").json()) == 1
    assert grace.delete(f"/api/notes/{mine.json()['id']}").status_code == 204
    assert grace.get("/api/notes").json() == []


def test_a_manager_lists_the_users_and_reads_their_notes(notes: Notes) -> None:
    grace = notes.browser("grace")
    grace.post("/api/notes", json={"content": "COBOL, first draft"})
    ada = notes.browser("ada", "notes-managers")

    assert ada.get("/api/users").json() == [{"id": "grace", "name": "Grace"}]
    found = ada.get("/api/users/grace/notes").json()
    assert [note["content"] for note in found] == ["COBOL, first draft"]
    assert ada.get("/api/notes").json() == []  # a manager is a user too


def test_a_user_is_refused_the_routes_of_a_manager(notes: Notes) -> None:
    grace = notes.browser("grace", "todo-managers")

    assert grace.get("/api/users").status_code == 403
    assert grace.get("/api/users/alan/notes").status_code == 403


def test_nobody_signed_in_gets_401(notes: Notes) -> None:
    nobody = TestClient(notes.app, base_url=PUBLIC_URL)

    for method, path in [
        ("GET", "/api/notes"),
        ("POST", "/api/notes"),
        ("DELETE", "/api/notes/1"),
        ("GET", "/api/users"),
        ("GET", "/api/users/grace/notes"),
    ]:
        assert nobody.request(method, path).status_code == 401, path
