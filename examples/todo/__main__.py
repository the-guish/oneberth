# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The to-do application alone: ``python -m todo``, from ``examples/``."""

from demo import start
from todo import new_todo_webapp

if __name__ == "__main__":
    start("todo", lambda data_dir: [new_todo_webapp(data_dir)], port=8010)
