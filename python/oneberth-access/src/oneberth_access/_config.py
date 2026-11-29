# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The identity provider an application trusts, its session and its roles."""

from __future__ import annotations

import ipaddress
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from oneberth_access._errors import ConfigError
from oneberth_access._roles import Roles, load_roles

MIN_SECRET = 32
DEFAULT_SCOPES = ("openid", "profile", "email")
DEFAULT_GROUPS_CLAIM = "groups"


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _checked_url(url: str, what: str, *, path: bool) -> None:
    """``https``, or ``http`` on a loopback host: nothing else crosses a network."""
    parts = urlsplit(url)
    plain = parts.scheme == "http" and is_loopback(parts.hostname or "")
    if (
        not (parts.scheme == "https" or plain)
        or not parts.hostname
        or parts.query
        or parts.fragment
        or parts.username
        or (not path and parts.path not in ("", "/"))
    ):
        shape = "an https URL" if path else "an https origin, with no path"
        raise ConfigError(f"{what} {url!r} is not {shape} (http on loopback alone)")


@dataclass(frozen=True, slots=True)
class IdentityProvider:
    """The OpenID Connect identity provider: an Okta authorization server, a
    Keycloak realm. The application is a confidential client of it."""

    issuer: str
    """Exactly as the identity provider's tokens write ``iss``."""
    client_id: str
    client_secret: str
    groups_claim: str = DEFAULT_GROUPS_CLAIM
    """Where the ID token holds the groups: a dotted path."""
    scopes: tuple[str, ...] = DEFAULT_SCOPES

    def __post_init__(self) -> None:
        if not isinstance(self.groups_claim, str) or isinstance(self.scopes, str):
            raise ConfigError(
                "the identity provider: groups_claim is a string, and scopes a list"
            )
        _checked_url(self.issuer, "the identity provider's issuer", path=True)
        if not self.client_id or not self.client_secret:
            raise ConfigError(
                "the identity provider needs a client_id and a client secret"
            )
        if not self.groups_claim:
            raise ConfigError("the identity provider needs a groups_claim")
        if "openid" not in self.scopes:
            raise ConfigError("the identity provider's scopes need 'openid'")

    @property
    def metadata_url(self) -> str:
        return self.issuer.rstrip("/") + "/.well-known/openid-configuration"

    def groups_of(self, claims: Mapping[str, Any]) -> frozenset[str]:
        """The groups the claims hold at ``groups_claim``: a string, or the
        strings of a list."""
        value = claim_at(claims, self.groups_claim)
        found: set[str] = set()
        if isinstance(value, str):
            found.add(value)
        elif isinstance(value, list):
            found.update(item for item in value if isinstance(item, str))
        found.discard("")
        return frozenset(found)


def claim_at(claims: Mapping[str, Any], path: str) -> Any:
    """The value at a dotted path. A claim whose name holds dots, such as a
    URL, is found whole first."""
    if path in claims:
        return claims[path]
    value: Any = claims
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return None
        value = value[part]
    return value


@dataclass(frozen=True, slots=True)
class Config:
    """What an application needs to sign people in and to keep their session."""

    public_url: str
    """The origin the browser sees, with no path: ``https://orders.example.com``."""
    identity_provider: IdentityProvider
    session_secret: str
    """The key that seals the cookies."""
    session_hours: float = 8
    """The longest life of a session. A new sign-in starts another."""
    recheck_minutes: float = 5
    """How long a session is trusted before the identity provider is asked again."""
    roles: Roles = field(default_factory=Roles)
    """The roles of the application, and the groups that hold each."""

    def __post_init__(self) -> None:
        _checked_url(self.public_url, "public_url", path=False)
        object.__setattr__(self, "public_url", self.public_url.rstrip("/").lower())
        if not isinstance(self.identity_provider, IdentityProvider):
            raise ConfigError("the configuration names no identity provider")
        if len(self.session_secret) < MIN_SECRET:
            raise ConfigError(f"the session secret has {MIN_SECRET} characters or more")
        if not self.session_hours > 0 or not self.recheck_minutes > 0:
            raise ConfigError("session_hours and recheck_minutes are positive")
        if not isinstance(self.roles, Roles):
            raise ConfigError("the configuration's roles are not a Roles")


_CONFIG_KEYS = {
    "public_url",
    "session_secret_env",
    "session_hours",
    "recheck_minutes",
    "identity_provider",
    "roles",
}
_IDENTITY_PROVIDER_KEYS = {
    "issuer",
    "client_id",
    "client_secret_env",
    "groups_claim",
    "scopes",
}


def read_config(
    table: Mapping[str, Any],
    *,
    base: Path = Path(),
    environ: Mapping[str, str] | None = None,
) -> Config:
    """A ``Config`` from a TOML table. A secret is the name of a variable, and
    the roles file a path relative to ``base``."""
    env = os.environ if environ is None else environ
    _no_unknown("the configuration", table, _CONFIG_KEYS)
    roles_file = table.get("roles")
    if roles_file is not None and (not isinstance(roles_file, str) or not roles_file):
        raise ConfigError("the configuration: roles is the path of a file")
    roles = Roles() if roles_file is None else load_roles(base / roles_file)
    entry = table.get("identity_provider")
    if not isinstance(entry, Mapping):
        raise ConfigError("the configuration has no [identity_provider] table")
    _no_unknown("the identity provider", entry, _IDENTITY_PROVIDER_KEYS)
    scopes = entry.get("scopes", DEFAULT_SCOPES)
    if not isinstance(scopes, list | tuple):
        raise ConfigError("the identity provider: scopes is a list")
    try:
        identity_provider = IdentityProvider(
            issuer=entry.get("issuer", ""),
            client_id=entry.get("client_id", ""),
            client_secret=_secret(env, entry, "client_secret_env"),
            groups_claim=entry.get("groups_claim", DEFAULT_GROUPS_CLAIM),
            scopes=tuple(scopes),
        )
        return Config(
            public_url=table.get("public_url", ""),
            identity_provider=identity_provider,
            session_secret=_secret(env, table, "session_secret_env"),
            session_hours=float(table.get("session_hours", 8)),
            recheck_minutes=float(table.get("recheck_minutes", 5)),
            roles=roles,
        )
    except ConfigError:
        raise
    except (TypeError, ValueError) as error:  # a value of the wrong type
        raise ConfigError(f"the configuration: {error}") from None


def load_config(path: str | os.PathLike[str]) -> Config:
    """A ``Config`` from a TOML file."""
    file = Path(path)
    try:
        with file.open("rb") as handle:
            table = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{file}: {error}") from None
    return read_config(table, base=file.parent)


def _no_unknown(where: str, table: Mapping[str, Any], known: set[str]) -> None:
    unknown = sorted(set(table) - known)
    if unknown:
        raise ConfigError(f"{where}: unknown keys {', '.join(unknown)}")


def _secret(environ: Mapping[str, str], table: Mapping[str, Any], key: str) -> str:
    """The value of the variable that ``table[key]`` names."""
    name = table.get(key)
    if not isinstance(name, str) or not name:
        raise ConfigError(f"the configuration names no {key}")
    if not environ.get(name):
        raise ConfigError(f"the variable {name} is not set")
    return environ[name]
