# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""Who is asking: a person or a service, as the provider's token describes it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

Kind = Literal["person", "service"]

SERVICE_ACCOUNT_PREFIX = "service-account-"
"""How Keycloak names the user behind a client's service account."""


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is asking, from a verified token or the session cookie."""

    issuer: str
    subject: str
    name: str
    email: str | None
    """The email, when the provider says it is verified; ``None`` otherwise."""
    roles: frozenset[str]
    """What the provider's roles claim holds, bound grants such as
    ``neorc/worker:queue-a`` included."""
    kind: Kind
    claims: Mapping[str, Any] = field(default_factory=dict, compare=False)
    """The claims of the token; for a session, what the cookie keeps of them."""
    resource: str | None = None
    """The resource the request acts on, once ``require`` has passed it: the
    route's path parameter, or the one resource of a bound grant. ``None``
    means every resource."""

    @classmethod
    def of(
        cls, claims: Mapping[str, Any], roles: frozenset[str], kind: Kind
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
            kind=kind,
            claims=dict(claims),
        )


def kind_of(claims: Mapping[str, Any]) -> Kind:
    """Whether a bearer token names a service or a person.

    A token from the client credentials grant names its client as the
    subject: Okta's ``cid``, RFC 9068's ``client_id``. Keycloak names a
    user of its own, ``service-account-<client>``.
    """
    subject = claims.get("sub")
    clients = {claims.get(key) for key in ("cid", "client_id", "azp")}
    if subject is not None and subject in clients:
        return "service"
    username = claims.get("preferred_username")
    if isinstance(username, str) and username.startswith(SERVICE_ACCOUNT_PREFIX):
        return "service"
    return "person"
