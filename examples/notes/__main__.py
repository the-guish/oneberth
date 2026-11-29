# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The notes application alone: ``python -m notes``, from ``examples/``."""

from demo import start
from notes import new_notes_webapp

if __name__ == "__main__":
    start("notes", lambda data_dir: [new_notes_webapp(data_dir)], port=8020)
