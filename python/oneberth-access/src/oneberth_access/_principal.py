# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Who is asking: the person of the session, as the ID token describes them,
with the roles and the permissions their groups give. For a call of another
application: the user it names, or its system user."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True, slots=True)
class Principal:
    """The person of a session, or the user of an application's call."""

    issuer: str
    subject: str
    name: str
    email: str | None
    """The email, when the identity provider says it is verified; ``None`` otherwise."""
    roles: frozenset[str]
    """The roles that the person's groups give, and the default role. For a
    call, the roles that list the calling application."""
    permissions: frozenset[str]
    """The permissions of those roles."""
    claims: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    """What the session keeps of the ID token, read-only. Kept out of ``repr``,
    since claims name people."""
    application: str | None = None
    """The calling application's name; ``None`` for a person's session."""

    @classmethod
    def of(
        cls,
        claims: Mapping[str, Any],
        roles: frozenset[str] = frozenset(),
        permissions: frozenset[str] = frozenset(),
    ) -> Principal:
        subject = str(claims["sub"])
        email = claims.get("email")
        verified = claims.get("email_verified") is True and isinstance(email, str)
        name = next(
            (
                value
                for key in ("name", "preferred_username", "email")
                if isinstance(value := claims.get(key), str) and value
            ),
            subject,
        )
        return cls(
            issuer=str(claims.get("iss", "")),
            subject=subject,
            name=name,
            email=email if verified else None,
            roles=roles,
            permissions=permissions,
            claims=MappingProxyType(dict(claims)),
        )
