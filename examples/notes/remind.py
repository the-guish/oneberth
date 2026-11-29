# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""A batch process: a reminder in the to-do list of every user.

    python -m notes.remind

The command runs from ``examples/``, with the secrets of ``demo.env``. It
calls the to-do application as the system user ``notes-app``, with no server
and no session of its own.
"""

from __future__ import annotations

import asyncio

from notes.app import HERE
from oneberth_access import Access

REMINDER = "Review your notes"


async def remind(access: Access) -> int:
    """Ask the to-do application for the reminder; how many users got it."""
    async with access.calling("todo") as todo:
        answer = await todo.post("/api/reminders", json={"description": REMINDER})
    answer.raise_for_status()
    added: int = answer.json()["added"]
    return added


if __name__ == "__main__":
    added = asyncio.run(remind(Access.from_file(HERE / "oneberth.toml")))
    print(f"To-do added {REMINDER!r} for {added} users.")
