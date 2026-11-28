# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The providers an application trusts, its policy file, and its session."""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_ID = re.compile(r"[a-z][a-z0-9-]{0,39}")
MIN_SECRET = 32
DEFAULT_SCOPES = ("openid", "profile", "email")


class ConfigError(ValueError):
    """The configuration cannot serve."""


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
class Provider:
    """One OpenID Connect provider: an Okta authorization server, a Keycloak realm."""

    id: str
    issuer: str
    """Exactly as the provider's tokens write ``iss``."""
    client_id: str = ""
    client_secret: str = ""
    """The browser's sign-in needs both. The application is a confidential client."""
    audience: str | None = None
    """The ``aud`` a bearer must hold. A provider without one accepts no bearer."""
    roles_claim: tuple[str, ...] = ("groups",)
    """Where the roles are: dotted paths, which may name ``{client_id}``."""
    title: str = ""
    scopes: tuple[str, ...] = DEFAULT_SCOPES

    def __post_init__(self) -> None:
        if isinstance(self.roles_claim, str) or isinstance(self.scopes, str):
            raise ConfigError(f"provider {self.id!r}: roles_claim and scopes are lists")
        if not _ID.fullmatch(self.id):
            raise ConfigError(f"{self.id!r} is not a provider id")
        _checked_url(self.issuer, f"provider {self.id!r}: the issuer", path=True)
        if bool(self.client_id) != bool(self.client_secret):
            raise ConfigError(
                f"provider {self.id!r}: a sign-in needs a client_id and a client secret"
            )
        if not self.signs_in and not self.audience:
            raise ConfigError(
                f"provider {self.id!r} needs a client, an audience, or both"
            )
        if not self.roles_claim or not all(self.roles_claim):
            raise ConfigError(f"provider {self.id!r} needs a roles_claim")
        if "openid" not in self.scopes:
            raise ConfigError(f"provider {self.id!r}: the scopes need 'openid'")

    @property
    def signs_in(self) -> bool:
        """Whether people sign in through this provider, in the browser."""
        return bool(self.client_secret)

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
    """What an application needs to sign people in and to decide what they may do."""

    public_url: str
    """The origin the browser sees, with no path: ``https://orders.example.com``."""
    policy: Path
    """The application's policy file: its roles and their permissions."""
    providers: tuple[Provider, ...] = ()
    session_secret: str = ""
    """The key that seals the cookies."""
    session_hours: float = 8
    """The longest life of a session. A new sign-in starts another."""
    recheck_minutes: float = 5
    """How long a session is trusted before the provider is asked again."""
    local_roles: tuple[str, ...] | None = None
    """Local mode: no provider, and every request holds these roles. Loopback only."""

    def __post_init__(self) -> None:
        _checked_url(self.public_url, "public_url", path=False)
        object.__setattr__(self, "public_url", self.public_url.rstrip("/").lower())
        object.__setattr__(self, "policy", Path(self.policy))
        if self.local_roles is not None:
            if isinstance(self.local_roles, str):
                raise ConfigError("local_roles is a list of roles")
            if self.providers:
                raise ConfigError("local_roles and providers do not go together")
            if not is_loopback(urlsplit(self.public_url).hostname or ""):
                raise ConfigError("local_roles needs a loopback public_url")
            return
        if not self.providers:
            raise ConfigError("the configuration names no provider, and no local_roles")
        for field in ("id", "issuer"):
            values = [getattr(p, field) for p in self.providers]
            if len(set(values)) != len(values):
                raise ConfigError(f"two providers have the same {field}")
        if (
            any(p.signs_in for p in self.providers)
            and len(self.session_secret) < MIN_SECRET
        ):
            raise ConfigError(f"the session secret has {MIN_SECRET} characters or more")
        if not self.session_hours > 0 or not self.recheck_minutes > 0:
            raise ConfigError("session_hours and recheck_minutes are positive")

    @property
    def local(self) -> bool:
        return self.local_roles is not None

    def provider(self, id: str) -> Provider | None:
        return next((p for p in self.providers if p.id == id), None)


_CONFIG_KEYS = {
    "public_url",
    "policy",
    "providers",
    "session_secret_env",
    "session_hours",
    "recheck_minutes",
    "local_roles",
}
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
    table: Mapping[str, Any],
    *,
    base: Path = Path(),
    environ: Mapping[str, str] | None = None,
) -> Config:
    """A ``Config`` from a TOML table. A secret is the name of a variable, and
    the policy's path is relative to ``base``."""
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
    if "policy" not in table:
        raise ConfigError("the configuration names no policy file")
    local = table.get("local_roles")
    try:
        return Config(
            public_url=table.get("public_url", ""),
            policy=base / str(table["policy"]),
            providers=tuple(providers),
            session_secret=_secret(env, table.get("session_secret_env")),
            session_hours=float(table.get("session_hours", 8)),
            recheck_minutes=float(table.get("recheck_minutes", 5)),
            local_roles=None if local is None else tuple(local),
        )
    except TypeError as error:
        raise ConfigError(f"the configuration: {error}") from None


def load_config(path: str | os.PathLike[str]) -> Config:
    """A ``Config`` from a TOML file. The policy's path is relative to the file."""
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


def _secret(environ: Mapping[str, str], name: str | None) -> str:
    if name is None:
        return ""
    if not environ.get(name):
        raise ConfigError(f"the variable {name} is not set")
    return environ[name]
