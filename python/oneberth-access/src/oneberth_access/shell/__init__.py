# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The shell: an icon rail over applications that run apart, each in a frame.

    python -m oneberth_access.shell shell.toml

``shell.toml`` lists the addresses of the applications, in the order of the
rail. The shell's server serves its page and that list. The page asks each
application for its title and its icon, from the browser. The shell imports
nothing of the applications and keeps no session.
"""

from oneberth_access.shell._app import create_shell
from oneberth_access.shell._config import (
    ShellConfig,
    load_shell_config,
    read_shell_config,
)

__all__ = ["ShellConfig", "create_shell", "load_shell_config", "read_shell_config"]
