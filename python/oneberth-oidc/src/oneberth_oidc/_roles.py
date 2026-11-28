# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The role map: what each role an application declares lets its holder do.

The provider gives a principal its roles. A role is held for every resource,
``neorc/user``, or bound to one, ``neorc/worker:queue-a``. A bound grant holds
on its resource alone: a route that names no resource refuses it, unless the
route acts on the resource of the caller's own grant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Decision:
    """Whether a principal may do something, and on which resource."""

    allowed: bool
    resource: str | None = None
    """The route's resource, or the one of a bound grant; ``None`` for every one."""


def parse_grant(text: str) -> tuple[str, str | None]:
    """A held role and its resource: ``neorc/worker:queue-a``. An empty
    resource, ``neorc/worker:``, is kept empty, and holds on nothing."""
    role, colon, resource = text.partition(":")
    return role, (resource if colon else None)


class RoleMap:
    """The permissions of each role, as the applications give them."""

    def __init__(self, roles: Mapping[str, Iterable[str]] | None = None) -> None:
        self._roles: dict[str, frozenset[str]] = {}
        for name, permissions in (roles or {}).items():
            if not name or ":" in name or any(c.isspace() for c in name):
                raise ValueError(f"{name!r} is not a role name: no ':' or spaces")
            self._roles[name] = frozenset(permissions)

    @classmethod
    def merge(cls, *maps: Mapping[str, Iterable[str]]) -> RoleMap:
        """One map from several. A role is declared once."""
        merged: dict[str, Iterable[str]] = {}
        for roles in maps:
            for name, permissions in roles.items():
                if name in merged:
                    raise ValueError(f"role {name!r} is declared twice")
                merged[name] = permissions
        return cls(merged)

    @property
    def roles(self) -> Mapping[str, frozenset[str]]:
        return dict(self._roles)

    def decide(
        self,
        held: Iterable[str],
        permission: str,
        resource: str | None = None,
        *,
        bound: bool = False,
    ) -> Decision:
        """Whether the roles ``held`` give ``permission`` on ``resource``.

        A grant for every resource holds on any, and on a route that names
        none. A bound grant holds on its own resource. With ``bound``, a
        route that names no resource accepts a bound grant and acts on its
        resource. Bound grants on two resources confine it to no one
        resource, so such a route refuses them. Unknown roles give nothing.
        """
        bound_to: set[str] = set()
        for text in held:
            role, grant_resource = parse_grant(text)
            if permission not in self._roles.get(role, frozenset()):
                continue
            if grant_resource == "":
                continue
            if grant_resource is None or grant_resource == resource:
                return Decision(True, resource)
            bound_to.add(grant_resource)
        if resource is None and bound and len(bound_to) == 1:
            return Decision(True, bound_to.pop())
        return Decision(False)
