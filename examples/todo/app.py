# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The to-do application: one list of items per user.

A user reads and changes their own items. A manager picks a user and reads
that user's items. The application stands alone: ``python -m todo``, from
``examples/``.

The notes application calls this one, as ``notes-app``. It adds an item for
the user of a note, and a reminder for every user. The role
``notes-application`` of ``roles.toml`` says what such a call may do.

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

from oneberth_access import Access, Principal, require
from todo._store import Item, TodoStore

HERE = Path(__file__).parent

# The permissions of roles.toml.
OwnReader = Annotated[Principal, Depends(require("own:read"))]
OwnAdder = Annotated[Principal, Depends(require("own:add"))]
OwnWriter = Annotated[Principal, Depends(require("own:write"))]
AllReader = Annotated[Principal, Depends(require("all:read"))]
AllReminder = Annotated[Principal, Depends(require("all:remind"))]


class ItemView(BaseModel):
    id: int
    description: str
    done: bool


class NewItem(BaseModel):
    description: str = Field(min_length=1, max_length=500)


class Done(BaseModel):
    done: bool


def _view(item: Item) -> ItemView:
    return ItemView(id=item.id, description=item.description, done=item.done)


class UserView(BaseModel):
    id: str
    name: str


class Reminded(BaseModel):
    added: int


def create_app(access: Access, store: TodoStore) -> FastAPI:
    """The application, on the sign-in of ``access`` and the items of ``store``."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store.open()
        try:
            yield
        finally:
            store.close()

    app = FastAPI(title="To-do", lifespan=lifespan)
    # The /auth routes, the session cookie and the checks on a request.
    access.install(app)

    @app.get("/api/items")
    async def my_items(who: OwnReader) -> list[ItemView]:
        items = await asyncio.to_thread(store.of, who.subject)
        return [_view(item) for item in items]

    @app.post("/api/items", status_code=201)
    async def add_item(body: NewItem, who: OwnAdder) -> ItemView:
        # A call of another application names its user by the subject alone. The
        # name a person goes by comes from their own sign-in.
        await asyncio.to_thread(
            store.remember, who.subject, who.name, replace=who.application is None
        )
        added = await asyncio.to_thread(store.add, who.subject, body.description)
        return _view(added)

    @app.put("/api/items/{item_id}/done")
    async def set_done(item_id: int, body: Done, who: OwnWriter) -> Done:
        # oneberth checked the permission. Whose item this is, is checked here.
        found = await asyncio.to_thread(store.set_done, who.subject, item_id, body.done)
        if not found:
            raise HTTPException(404, f"you have no item {item_id}")
        return body

    @app.delete("/api/items/{item_id}", status_code=204)
    async def delete_item(item_id: int, who: OwnWriter) -> None:
        found = await asyncio.to_thread(store.delete, who.subject, item_id)
        if not found:
            raise HTTPException(404, f"you have no item {item_id}")

    @app.post("/api/reminders", status_code=201)
    async def remind(body: NewItem, who: AllReminder) -> Reminded:
        """An item for every user the application knows: a batch process of the
        notes application."""
        added = await asyncio.to_thread(store.add_for_everyone, body.description)
        return Reminded(added=added)

    @app.get("/api/users")
    async def users(who: AllReader) -> list[UserView]:
        """The users a manager picks from: everyone with an item."""
        found = await asyncio.to_thread(store.users)
        return [UserView(id=user, name=name) for user, name in found]

    @app.get("/api/users/{user_id}/items")
    async def items_of(user_id: str, who: AllReader) -> list[ItemView]:
        items = await asyncio.to_thread(store.of, user_id)
        return [_view(item) for item in items]

    # The page, which is the application's own. After the routes, which come
    # first.
    app.mount("/", StaticFiles(directory=HERE / "ui", html=True))
    return app
