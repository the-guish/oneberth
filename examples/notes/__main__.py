# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Start the notes application alone: ``python -m notes``, from ``examples/``."""

import uvicorn

if __name__ == "__main__":
    # The address is the public_url of oneberth.toml.
    uvicorn.run("notes.app:app", host="localhost", port=8020)
