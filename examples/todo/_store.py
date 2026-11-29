# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The to-do items, in one SQLite file: ``user_id``, ``description``, ``done``.

Every method that changes an item names its user, and the SQL holds the
check of ownership: an item of another user is not found.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    user_id TEXT NOT NULL,
    description TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS items_of_user ON items (user_id);
"""


@dataclass(frozen=True, slots=True)
class Item:
    id: int
    user_id: str
    description: str
    done: bool


class TodoStore:
    """The items of every user. One connection, used by one thread at a time."""

    def __init__(self, path: Path | str) -> None:
        self._path = str(path)
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None

    def open(self) -> None:
        self._db = sqlite3.connect(self._path, check_same_thread=False)
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def _run(self, sql: str, *values: object) -> sqlite3.Cursor:
        assert self._db is not None, "the store is not open"
        with self._lock, self._db:
            return self._db.execute(sql, values)

    def add(self, user_id: str, description: str) -> Item:
        added = self._run(
            "INSERT INTO items (user_id, description) VALUES (?, ?)",
            user_id,
            description,
        )
        assert added.lastrowid is not None
        return Item(added.lastrowid, user_id, description, False)

    def of(self, user_id: str) -> list[Item]:
        """The items of one user, oldest first."""
        rows = self._run(
            "SELECT id, user_id, description, done FROM items "
            "WHERE user_id = ? ORDER BY id",
            user_id,
        ).fetchall()
        return [Item(id, user, text, bool(done)) for id, user, text, done in rows]

    def set_done(self, user_id: str, item_id: int, done: bool) -> bool:
        """Whether ``user_id`` has that item; it is then done, or open again."""
        changed = self._run(
            "UPDATE items SET done = ? WHERE id = ? AND user_id = ?",
            int(done),
            item_id,
            user_id,
        )
        return changed.rowcount == 1

    def delete(self, user_id: str, item_id: int) -> bool:
        """Whether ``user_id`` had that item; it is then gone."""
        gone = self._run(
            "DELETE FROM items WHERE id = ? AND user_id = ?", item_id, user_id
        )
        return gone.rowcount == 1

    def users(self) -> list[str]:
        """Every user with at least one item."""
        rows = self._run("SELECT DISTINCT user_id FROM items ORDER BY user_id")
        return [user for (user,) in rows.fetchall()]
