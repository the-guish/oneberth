# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The to-do application: one list of items per user.

A user reads and changes their own list. A manager picks a user and reads
that user's list. ``new_todo_webapp`` gives the component that oneberth
composes: alone in ``python -m todo``, and beside ``notes`` in ``composed``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, Field

from oneberth.identity import Access, Principal, Role, RoleTable
from oneberth.web import Asking, Component, Context, Refusal, permit
from todo._store import Item, TodoStore

NAME = "todo"

OWN_READ = "todo/own:read"
OWN_WRITE = "todo/own:write"
ALL_READ = "todo/all:read"

USER = "todo/user"
MANAGER = "todo/manager"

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


class ItemView(BaseModel):
    id: int
    description: str
    done: bool


class NewItem(BaseModel):
    description: str = Field(min_length=1, max_length=500)


class Done(BaseModel):
    done: bool


class UserView(BaseModel):
    id: uuid.UUID
    name: str


def _view(item: Item) -> ItemView:
    return ItemView(id=item.id, description=item.description, done=item.done)


def _user_id(principal: Principal) -> str:
    """Whose list a request acts on: the person who asks."""
    if principal.user is None:
        raise Refusal(403, "Forbidden", "a list belongs to a person")
    return str(principal.user.id)


def new_todo_webapp(data_dir: Path | str) -> Component:
    """The to-do component, with its items in ``todo.db`` under ``data_dir``."""
    store = TodoStore(Path(data_dir) / "todo.db")
    started: dict[str, Access] = {}
    router = APIRouter()

    @router.get("/items", dependencies=[permit(OWN_READ)])
    async def my_items(principal: Asking) -> list[ItemView]:
        items = await asyncio.to_thread(store.of, _user_id(principal))
        return [_view(item) for item in items]

    @router.post("/items", status_code=201, dependencies=[permit(OWN_WRITE)])
    async def add_item(body: NewItem, principal: Asking) -> ItemView:
        added = await asyncio.to_thread(
            store.add, _user_id(principal), body.description
        )
        return _view(added)

    @router.put("/items/{item_id}/done", dependencies=[permit(OWN_WRITE)])
    async def set_done(item_id: int, body: Done, principal: Asking) -> Done:
        # oneberth checked the permission. Whose item this is, is checked here.
        found = await asyncio.to_thread(
            store.set_done, _user_id(principal), item_id, body.done
        )
        if not found:
            raise Refusal(404, "NotFound", f"you have no item {item_id}")
        return body

    @router.delete(
        "/items/{item_id}", status_code=204, dependencies=[permit(OWN_WRITE)]
    )
    async def delete_item(item_id: int, principal: Asking) -> None:
        found = await asyncio.to_thread(store.delete, _user_id(principal), item_id)
        if not found:
            raise Refusal(404, "NotFound", f"you have no item {item_id}")

    @router.get("/users", dependencies=[permit(ALL_READ)])
    async def users() -> list[UserView]:
        """The users a manager picks from: everyone with an item."""
        found: list[UserView] = []
        for user_id in await asyncio.to_thread(store.users):
            user = await started["access"].store.user(uuid.UUID(user_id))
            if user is not None:
                name = user.name or user.email or user.subject
                found.append(UserView(id=user.id, name=name))
        return sorted(found, key=lambda user: user.name)

    @router.get("/users/{user_id}/items", dependencies=[permit(ALL_READ)])
    async def items_of(user_id: uuid.UUID) -> list[ItemView]:
        items = await asyncio.to_thread(store.of, str(user_id))
        return [_view(item) for item in items]

    @asynccontextmanager
    async def lifespan(context: Context) -> AsyncIterator[None]:
        store.open()
        started["access"] = context.access
        try:
            yield
        finally:
            store.close()

    return Component(NAME, ROLES, router, lifespan=lifespan, title="To-do")
