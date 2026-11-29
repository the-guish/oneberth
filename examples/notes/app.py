# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The notes application: the notes each user keeps.

A user reads and changes their own notes. A manager picks a user and reads
that user's notes. The application stands alone: ``python -m notes``, from
``examples/``.

oneberth gives it two things. ``Access`` signs people in with the identity
provider that ``oneberth.toml`` names, and reads the roles of ``roles.toml``.
``require`` names the permission a route needs.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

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
