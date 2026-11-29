# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The notes application: the notes each user keeps.

A user reads and changes their own notes. A manager picks a user and reads
that user's notes. ``new_notes_webapp`` gives the component that oneberth
composes: alone in ``python -m notes``, and beside ``todo`` in ``composed``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, Field

from notes._store import Note, NotesStore
from oneberth.identity import Access, Principal, Role, RoleTable
from oneberth.web import Asking, Component, Context, Refusal, permit

NAME = "notes"

OWN_READ = "notes/own:read"
OWN_WRITE = "notes/own:write"
ALL_READ = "notes/all:read"

USER = "notes/user"
MANAGER = "notes/manager"

ROLES = RoleTable(
    app=NAME,
    permissions=frozenset({OWN_READ, OWN_WRITE, ALL_READ}),
    roles=(
        Role(USER, frozenset({OWN_READ, OWN_WRITE}), people=True),
        Role(MANAGER, frozenset({ALL_READ}), people=True),
    ),
    # Every person who may sign in is a user. A [[grant]] makes a manager.
    default=USER,
)


class NoteView(BaseModel):
    id: int
    content: str


class NewNote(BaseModel):
    content: str = Field(min_length=1, max_length=10_000)


class UserView(BaseModel):
    id: uuid.UUID
    name: str


def _view(note: Note) -> NoteView:
    return NoteView(id=note.id, content=note.content)


def _user_id(principal: Principal) -> str:
    """Whose notes a request acts on: the person who asks."""
    if principal.user is None:
        raise Refusal(403, "Forbidden", "a note belongs to a person")
    return str(principal.user.id)


def new_notes_webapp(data_dir: Path | str) -> Component:
    """The notes component, with its notes in ``notes.db`` under ``data_dir``."""
    store = NotesStore(Path(data_dir) / "notes.db")
    started: dict[str, Access] = {}
    router = APIRouter()

    @router.get("/notes", dependencies=[permit(OWN_READ)])
    async def my_notes(principal: Asking) -> list[NoteView]:
        notes = await asyncio.to_thread(store.of, _user_id(principal))
        return [_view(note) for note in notes]

    @router.post("/notes", status_code=201, dependencies=[permit(OWN_WRITE)])
    async def add_note(body: NewNote, principal: Asking) -> NoteView:
        added = await asyncio.to_thread(store.add, _user_id(principal), body.content)
        return _view(added)

    @router.delete(
        "/notes/{note_id}", status_code=204, dependencies=[permit(OWN_WRITE)]
    )
    async def delete_note(note_id: int, principal: Asking) -> None:
        # oneberth checked the permission. Whose note this is, is checked here.
        found = await asyncio.to_thread(store.delete, _user_id(principal), note_id)
        if not found:
            raise Refusal(404, "NotFound", f"you have no note {note_id}")

    @router.get("/users", dependencies=[permit(ALL_READ)])
    async def users() -> list[UserView]:
        """The users a manager picks from: everyone with a note."""
        found: list[UserView] = []
        for user_id in await asyncio.to_thread(store.users):
            user = await started["access"].store.user(uuid.UUID(user_id))
            if user is not None:
                name = user.name or user.email or user.subject
                found.append(UserView(id=user.id, name=name))
        return sorted(found, key=lambda user: user.name)

    @router.get("/users/{user_id}/notes", dependencies=[permit(ALL_READ)])
    async def notes_of(user_id: uuid.UUID) -> list[NoteView]:
        notes = await asyncio.to_thread(store.of, str(user_id))
        return [_view(note) for note in notes]

    @asynccontextmanager
    async def lifespan(context: Context) -> AsyncIterator[None]:
        store.open()
        started["access"] = context.access
        try:
            yield
        finally:
            store.close()

    return Component(NAME, ROLES, router, lifespan=lifespan, title="Notes")
