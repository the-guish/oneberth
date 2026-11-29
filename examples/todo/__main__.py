# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Start the to-do application alone: ``python -m todo``, from ``examples/``."""

import uvicorn

if __name__ == "__main__":
    # The address is the public_url of oneberth.toml.
    uvicorn.run("todo.app:app", host="localhost", port=8010)
