# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The roles of an application: one TOML file, ``roles.toml``.

    default_role = "user"            # optional

    [roles.user]
    permissions = ["own:read", "own:write"]
    groups = ["todo-users"]          # optional

    [roles.manager]
    permissions = ["all:read"]
    groups = ["todo-managers"]

    [roles.notes-application]
    permissions = ["own:add"]
    applications = ["notes-app"]     # optional

A permission is an opaque string that the application chooses. A group of the
identity provider gives each role that names it, and every signed-in person
holds the default role. A calling application holds each role that lists it,
and never the default role. A role inherits nothing from another.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from oneberth_access._errors import ConfigError

_FILE_KEYS = frozenset({"default_role", "roles"})
_ROLE_KEYS = frozenset({"permissions", "groups", "applications"})
"""The keys of a role. Each one is a list of non-empty strings, empty when the
role leaves it out."""


@dataclass(frozen=True, slots=True)
class Role:
    """One role: what it may do, and the groups and the calling applications
    that hold it."""

    name: str
    permissions: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()
    applications: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Roles:
    """The roles of an application. ``Roles()`` holds none."""

    roles: tuple[Role, ...] = ()
    default_role: str | None = None
    """The role of every signed-in person, or ``None``."""
    _names: frozenset[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        names = [role.name for role in self.roles]
        if len(set(names)) != len(names):
            raise ConfigError("the roles: a role is named twice")
        if self.default_role is not None and self.default_role not in names:
            raise ConfigError(
                f"the roles: default_role {self.default_role!r} is not a role"
            )
        object.__setattr__(self, "_names", frozenset(names))

    @property
    def names(self) -> frozenset[str]:
        """The names of the roles."""
        return self._names

    def roles_of(self, groups: Iterable[str]) -> frozenset[str]:
        """The roles that a person of these groups holds: the default role, and
        each role that one of the groups holds."""
        held = set(groups)
        found = {role.name for role in self.roles if role.groups & held}
        if self.default_role is not None:
            found.add(self.default_role)
        return frozenset(found)

    def roles_of_application(self, application: str) -> frozenset[str]:
        """The roles that a calling application holds: each role that lists it.
        The default role is for signed-in people, and a call does not hold it."""
        return frozenset(
            role.name for role in self.roles if application in role.applications
        )

    def permissions_of(self, roles: Iterable[str]) -> frozenset[str]:
        """The permissions of these roles together."""
        wanted = set(roles)
        return frozenset(
            permission
            for role in self.roles
            if role.name in wanted
            for permission in role.permissions
        )

    def named_groups(self, groups: Iterable[str]) -> frozenset[str]:
        """The groups, out of these, that give a role."""
        named = {group for role in self.roles for group in role.groups}
        return frozenset(named.intersection(groups))

    @property
    def permissions(self) -> frozenset[str]:
        """Every permission that a role of the file holds."""
        return self.permissions_of(self._names)


def read_roles(table: Mapping[str, Any], *, source: str = "the roles") -> Roles:
    """The ``Roles`` of a TOML table. ``source`` names the file in an error."""
    _no_unknown(source, table, _FILE_KEYS)
    entries = table.get("roles", {})
    if not isinstance(entries, Mapping):
        raise ConfigError(f"{source}: roles is a table of roles")
    roles = []
    for name, entry in entries.items():
        where = f"{source}: role {name!r}"
        if not name:
            raise ConfigError(f"{source}: a role has an empty name")
        if not isinstance(entry, Mapping):
            raise ConfigError(f"{where} is not a table")
        _no_unknown(where, entry, _ROLE_KEYS)
        roles.append(
            Role(
                name=name,
                permissions=_strings(where, entry, "permissions"),
                groups=_strings(where, entry, "groups"),
                applications=_strings(where, entry, "applications"),
            )
        )
    default_role = table.get("default_role")
    if default_role is not None and (
        not isinstance(default_role, str) or default_role not in entries
    ):
        raise ConfigError(f"{source}: default_role {default_role!r} is not a role")
    return Roles(tuple(roles), default_role)


def load_roles(path: str | os.PathLike[str]) -> Roles:
    """The ``Roles`` of a TOML file."""
    file = Path(path)
    try:
        with file.open("rb") as handle:
            table = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{file}: {error}") from None
    return read_roles(table, source=str(file))


def _strings(where: str, entry: Mapping[str, Any], key: str) -> frozenset[str]:
    value = entry.get(key, [])
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item for item in value
    ):
        raise ConfigError(f"{where}: {key} is a list of non-empty strings")
    return frozenset(value)


def _no_unknown(where: str, table: Mapping[str, Any], known: frozenset[str]) -> None:
    unknown = sorted(set(table) - known)
    if unknown:
        raise ConfigError(f"{where}: unknown keys {', '.join(unknown)}")
