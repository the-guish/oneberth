# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The providers an application trusts, and where their tokens keep the roles."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

_ID = re.compile(r"[a-z][a-z0-9-]{0,39}")
MIN_SECRET = 32
DEFAULT_SCOPES = ("openid", "email", "profile")


class ConfigError(ValueError):
    """The configuration cannot serve."""


@dataclass(frozen=True, slots=True)
class Provider:
    """One OpenID Connect provider: an Okta authorization server, a Keycloak realm."""

    id: str
    issuer: str
    """Exactly as the provider's tokens write ``iss``."""
    client_id: str
    client_secret: str = ""
    """The browser's sign-in needs it. A provider without one serves bearers alone."""
    audience: str | None = None
    """The ``aud`` a bearer token must hold. A provider without one serves
    the browser alone."""
    roles_claim: tuple[str, ...] = ("groups",)
    """Where the roles are: dotted paths, which may name ``{client_id}``."""
    title: str = ""
    scopes: tuple[str, ...] = DEFAULT_SCOPES

    def __post_init__(self) -> None:
        if isinstance(self.roles_claim, str):
            object.__setattr__(self, "roles_claim", (self.roles_claim,))
        if not _ID.fullmatch(self.id):
            raise ConfigError(f"{self.id!r} is not a provider id")
        if not self.issuer or not self.client_id:
            raise ConfigError(f"provider {self.id!r} needs an issuer and a client_id")
        if not self.roles_claim:
            raise ConfigError(f"provider {self.id!r} needs a roles_claim")
        if "openid" not in self.scopes:
            raise ConfigError(f"provider {self.id!r}: the scopes need 'openid'")

    @property
    def metadata_url(self) -> str:
        return self.issuer.rstrip("/") + "/.well-known/openid-configuration"

    def roles_of(self, claims: Mapping[str, Any]) -> frozenset[str]:
        """The roles the claims hold, at every path of ``roles_claim``."""
        found: set[str] = set()
        for path in self.roles_claim:
            value = claim_at(claims, path.replace("{client_id}", self.client_id))
            if isinstance(value, str):
                found.add(value)
            elif isinstance(value, list):
                found.update(item for item in value if isinstance(item, str))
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
    """What an application needs to sign people in and check bearers."""

    public_url: str
    """The origin the browser sees, with no path: ``https://neorc.example.com``."""
    session_secret: str
    """The key that signs the session cookie."""
    providers: tuple[Provider, ...]
    session_hours: float = 12

    def __post_init__(self) -> None:
        parts = urlsplit(self.public_url)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            raise ConfigError(f"public_url {self.public_url!r} is an origin, no path")
        object.__setattr__(self, "public_url", self.public_url.rstrip("/").lower())
        if len(self.session_secret) < MIN_SECRET:
            raise ConfigError(f"the session secret has {MIN_SECRET} characters or more")
        ids = [p.id for p in self.providers]
        if len(set(ids)) != len(ids):
            raise ConfigError("two providers have the same id")
        if self.session_hours <= 0:
            raise ConfigError("session_hours is positive")

    def provider(self, id: str) -> Provider | None:
        return next((p for p in self.providers if p.id == id), None)


_CONFIG_KEYS = {"public_url", "session_secret_env", "session_hours", "providers"}
_PROVIDER_KEYS = {
    "issuer",
    "client_id",
    "client_secret_env",
    "audience",
    "roles_claim",
    "title",
    "scopes",
}


def read_config(
    table: Mapping[str, Any], environ: Mapping[str, str] | None = None
) -> Config:
    """A ``Config`` from a TOML table. A secret is the name of a variable."""
    env = os.environ if environ is None else environ
    _no_unknown("the configuration", table, _CONFIG_KEYS)
    providers = []
    for id, entry in dict(table.get("providers", {})).items():
        _no_unknown(f"provider {id!r}", entry, _PROVIDER_KEYS)
        claim = entry.get("roles_claim", ["groups"])
        providers.append(
            Provider(
                id=id,
                issuer=entry.get("issuer", ""),
                client_id=entry.get("client_id", ""),
                client_secret=_secret(env, entry.get("client_secret_env")),
                audience=entry.get("audience"),
                roles_claim=(claim,) if isinstance(claim, str) else tuple(claim),
                title=entry.get("title", ""),
                scopes=tuple(entry.get("scopes", DEFAULT_SCOPES)),
            )
        )
    return Config(
        public_url=table.get("public_url", ""),
        session_secret=_secret(env, table.get("session_secret_env")),
        providers=tuple(providers),
        session_hours=float(table.get("session_hours", 12)),
    )


def _no_unknown(where: str, table: Mapping[str, Any], known: set[str]) -> None:
    unknown = sorted(set(table) - known)
    if unknown:
        raise ConfigError(f"{where}: unknown keys {', '.join(unknown)}")


def _secret(environ: Mapping[str, str], name: str | None) -> str:
    if name is None:
        return ""
    if name not in environ:
        raise ConfigError(f"the variable {name} is not set")
    return environ[name]
