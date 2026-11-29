# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Sign-in with OpenID Connect, and the session, for a FastAPI application.

    access = Access.from_file("oneberth.toml")
    access.install(app)

    @app.get("/me")
    def me(who: Annotated[Principal, Depends(signed_in)]): ...

    @app.get("/reports")
    def reports(who: Annotated[Principal, Depends(require("reports:read"))]): ...

The backend signs people in with the identity provider, and the browser holds
a sealed cookie that no script can read. The groups of the identity provider
give the roles of ``roles.toml``, and each role its permissions.

An application calls another as itself, for a user or for a batch process::

    async with access.calling("todo", user=who) as todo:
        await todo.post("/api/items", json={"description": "…"})
"""

from oneberth_access._access import Access, require, signed_in
from oneberth_access._checks import Refusal
from oneberth_access._config import (
    Application,
    Call,
    Config,
    IdentityProvider,
    load_config,
    read_config,
)
from oneberth_access._errors import ConfigError
from oneberth_access._principal import Principal
from oneberth_access._roles import Role, Roles, load_roles, read_roles

__all__ = [
    "Access",
    "Application",
    "Call",
    "Config",
    "ConfigError",
    "IdentityProvider",
    "Principal",
    "Refusal",
    "Role",
    "Roles",
    "load_config",
    "load_roles",
    "read_config",
    "read_roles",
    "require",
    "signed_in",
]
