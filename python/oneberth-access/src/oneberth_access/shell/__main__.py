# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Start the shell: ``python -m oneberth_access.shell shell.toml``.

The command needs uvicorn, from the extra ``oneberth-access[shell]``.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from oneberth_access._errors import ConfigError
from oneberth_access.shell._app import create_shell
from oneberth_access.shell._config import load_shell_config


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m oneberth_access.shell",
        description="The icon rail over the applications of shell.toml.",
    )
    parser.add_argument("config", help="the shell's TOML file")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8000)
    arguments = parser.parse_args(argv)
    try:
        config = load_shell_config(arguments.config)
    except ConfigError as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    try:
        import uvicorn
    except ImportError:
        parser.exit(1, f"{parser.prog} needs uvicorn: oneberth-access[shell]\n")
    uvicorn.run(create_shell(config), host=arguments.host, port=arguments.port)


if __name__ == "__main__":
    main()
