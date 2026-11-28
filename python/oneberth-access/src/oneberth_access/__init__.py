# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Sign-in, sessions and roles for a FastAPI application.

    access = Access.from_file("access.toml")
    access.install(app)

    @app.get("/orders", dependencies=[Depends(require("orders", "read"))])
    def orders(): ...

The backend signs people in against an OpenID Connect provider, and the browser
holds a sealed cookie that no script can read. A policy file says what each role
may do.
See docs/specs/access.md.
"""

from oneberth_access._access import Access, require, signed_in
from oneberth_access._checks import Refusal
from oneberth_access._config import (
    Config,
    ConfigError,
    Provider,
    load_config,
    read_config,
)
from oneberth_access._policy import Policy
from oneberth_access._principal import Kind, Principal

__all__ = [
    "Access",
    "Config",
    "ConfigError",
    "Kind",
    "Policy",
    "Principal",
    "Provider",
    "Refusal",
    "load_config",
    "read_config",
    "require",
    "signed_in",
]
