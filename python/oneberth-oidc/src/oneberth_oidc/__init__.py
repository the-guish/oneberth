# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Sign-in and roles for an application, against an OpenID Connect provider.

The provider issues every token, and nothing is stored here. See
docs/specs/oidc.md.
"""

from oneberth_oidc._auth import Auth, require
from oneberth_oidc._checks import (
    Refusal,
    RequestChecks,
    bearer_of,
    check_request,
    safe_return_to,
    session_cookie,
)
from oneberth_oidc._component import Component
from oneberth_oidc._config import (
    Config,
    ConfigError,
    Provider,
    claim_at,
    read_config,
)
from oneberth_oidc._principal import Kind, Principal, kind_of
from oneberth_oidc._roles import Decision, RoleMap, parse_grant

__all__ = [
    "Auth",
    "Component",
    "Config",
    "ConfigError",
    "Decision",
    "Kind",
    "Principal",
    "Provider",
    "Refusal",
    "RequestChecks",
    "RoleMap",
    "bearer_of",
    "check_request",
    "claim_at",
    "kind_of",
    "parse_grant",
    "read_config",
    "require",
    "safe_return_to",
    "session_cookie",
]
