# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Sign-in with OpenID Connect, and the session, for a FastAPI application.

    access = Access.from_file("oneberth.toml")
    access.install(app)

    @app.get("/me")
    def me(who: Annotated[Principal, Depends(signed_in)]): ...

The backend signs people in with the identity provider, and the browser holds
a sealed cookie that no script can read.
"""

from oneberth_access._access import Access, signed_in
from oneberth_access._checks import Refusal
from oneberth_access._config import (
    Config,
    ConfigError,
    IdentityProvider,
    load_config,
    read_config,
)
from oneberth_access._principal import Principal

__all__ = [
    "Access",
    "Config",
    "ConfigError",
    "IdentityProvider",
    "Principal",
    "Refusal",
    "load_config",
    "read_config",
    "signed_in",
]
