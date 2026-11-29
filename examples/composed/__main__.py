# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Both applications in one backend: ``python -m composed``, from ``examples/``.

It imports each application's component and gives both to oneberth. Each
keeps its addresses, ``/todo/…`` and ``/notes/…``, its roles and its file.
A person signs in once and is one user in both.
"""

from demo import start
from notes import new_notes_webapp
from todo import new_todo_webapp

if __name__ == "__main__":
    start(
        "composed",
        lambda data_dir: [new_todo_webapp(data_dir), new_notes_webapp(data_dir)],
        port=8000,
    )
