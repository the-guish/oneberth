# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Start the to-do application alone: ``python -m todo``, from ``examples/``."""

import uvicorn

from oneberth_access import Access
from todo._store import TodoStore
from todo.app import HERE, create_app

if __name__ == "__main__":
    (HERE / "data").mkdir(exist_ok=True)
    app = create_app(
        Access.from_file(HERE / "oneberth.toml"),
        TodoStore(HERE / "data" / "todo.db"),
    )
    # The address is the public_url of oneberth.toml.
    uvicorn.run(app, host="localhost", port=8010)
