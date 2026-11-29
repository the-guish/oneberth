# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The notes application: the notes each user keeps.

A user reads and changes their own notes. A manager picks a user and reads
that user's notes. The application stands alone: ``python -m notes``, from
``examples/``.

A user makes a note a to-do. The application then calls the to-do
application for that user, as ``[calls.todo]`` of ``oneberth.toml`` names it.

oneberth gives it two things. ``Access`` signs people in with the identity
provider that ``oneberth.toml`` names, and reads the roles of ``roles.toml``.
``require`` names the permission a route needs.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import httpx2
from fastapi import Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from notes._store import Note, NotesStore
from oneberth_access import Access, Principal, require

HERE = Path(__file__).parent

# The permissions of roles.toml.
OwnReader = Annotated[Principal, Depends(require("own:read"))]
OwnWriter = Annotated[Principal, Depends(require("own:write"))]
AllReader = Annotated[Principal, Depends(require("all:read"))]


class NoteView(BaseModel):
    id: int
    content: str


class NewNote(BaseModel):
    content: str = Field(min_length=1, max_length=10_000)


def _view(note: Note) -> NoteView:
    return NoteView(id=note.id, content=note.content)


class UserView(BaseModel):
    id: str
    name: str


def create_app(access: Access, store: NotesStore) -> FastAPI:
    """The application, on the sign-in of ``access`` and the notes of ``store``."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store.open()
        try:
            yield
        finally:
            store.close()

    app = FastAPI(title="Notes", lifespan=lifespan)
    # The /auth routes, the session cookie and the checks on a request.
    access.install(app)

    @app.get("/api/notes")
    async def my_notes(who: OwnReader) -> list[NoteView]:
        notes = await asyncio.to_thread(store.of, who.subject)
        return [_view(note) for note in notes]

    @app.post("/api/notes", status_code=201)
    async def add_note(body: NewNote, who: OwnWriter) -> NoteView:
        await asyncio.to_thread(store.remember, who.subject, who.name)
        added = await asyncio.to_thread(store.add, who.subject, body.content)
        return _view(added)

    @app.post("/api/notes/{note_id}/to-do", status_code=201)
    async def make_it_a_to_do(note_id: int, who: OwnWriter) -> dict[str, Any]:
        """An item of the to-do application, for this user, with the note's
        content. The to-do application's answer is the answer."""
        note = await asyncio.to_thread(store.get, who.subject, note_id)
        if note is None:
            raise HTTPException(404, f"you have no note {note_id}")
        try:
            async with access.calling("todo", user=who) as todo:
                answer = await todo.post(
                    "/api/items", json={"description": note.content}
                )
        except httpx2.HTTPError:
            raise HTTPException(502, "the to-do application is out of reach") from None
        if answer.status_code != 201:
            raise HTTPException(
                502, f"the to-do application answered {answer.status_code}"
            )
        item: dict[str, Any] = answer.json()
        return item

    @app.delete("/api/notes/{note_id}", status_code=204)
    async def delete_note(note_id: int, who: OwnWriter) -> None:
        # oneberth checked the permission. Whose note this is, is checked here.
        found = await asyncio.to_thread(store.delete, who.subject, note_id)
        if not found:
            raise HTTPException(404, f"you have no note {note_id}")

    @app.get("/api/users")
    async def users(who: AllReader) -> list[UserView]:
        """The users a manager picks from: everyone with a note."""
        found = await asyncio.to_thread(store.users)
        return [UserView(id=user, name=name) for user, name in found]

    @app.get("/api/users/{user_id}/notes")
    async def notes_of(user_id: str, who: AllReader) -> list[NoteView]:
        notes = await asyncio.to_thread(store.of, user_id)
        return [_view(note) for note in notes]

    # The page, which is the application's own. After the routes, which come
    # first.
    app.mount("/", StaticFiles(directory=HERE / "ui", html=True))
    return app
