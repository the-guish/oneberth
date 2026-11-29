# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Start the notes application alone: ``python -m notes``, from ``examples/``."""

import uvicorn

from notes._store import NotesStore
from notes.app import HERE, create_app
from oneberth_access import Access

if __name__ == "__main__":
    (HERE / "data").mkdir(exist_ok=True)
    app = create_app(
        Access.from_file(HERE / "oneberth.toml"),
        NotesStore(HERE / "data" / "notes.db"),
    )
    # The address is the public_url of oneberth.toml.
    uvicorn.run(app, host="localhost", port=8020)
