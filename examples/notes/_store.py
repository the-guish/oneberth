# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The notes, in one SQLite file: ``user_id``, ``content``.

Every method that changes a note names its user, and the SQL holds the check
of ownership: a note of another user is not found.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    user_id TEXT NOT NULL,
    content TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS notes_of_user ON notes (user_id);
"""


@dataclass(frozen=True, slots=True)
class Note:
    id: int
    user_id: str
    content: str


class NotesStore:
    """The notes of every user. One connection, used by one thread at a time."""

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

    def add(self, user_id: str, content: str) -> Note:
        added = self._run(
            "INSERT INTO notes (user_id, content) VALUES (?, ?)", user_id, content
        )
        assert added.lastrowid is not None
        return Note(added.lastrowid, user_id, content)

    def of(self, user_id: str) -> list[Note]:
        """The notes of one user, oldest first."""
        rows = self._run(
            "SELECT id, user_id, content FROM notes WHERE user_id = ? ORDER BY id",
            user_id,
        ).fetchall()
        return [Note(id, user, content) for id, user, content in rows]

    def delete(self, user_id: str, note_id: int) -> bool:
        """Whether ``user_id`` had that note; it is then gone."""
        gone = self._run(
            "DELETE FROM notes WHERE id = ? AND user_id = ?", note_id, user_id
        )
        return gone.rowcount == 1

    def users(self) -> list[str]:
        """Every user with at least one note."""
        rows = self._run("SELECT DISTINCT user_id FROM notes ORDER BY user_id")
        return [user for (user,) in rows.fetchall()]
