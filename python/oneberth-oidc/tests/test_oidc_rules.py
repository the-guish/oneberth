# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The pure parts: role decisions, where the roles are, the configuration,
the checks on a request and where a sign-in may return."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import APIRouter

from oneberth_oidc import (
    Component,
    Config,
    ConfigError,
    Decision,
    Provider,
    RoleMap,
    check_request,
    kind_of,
    read_config,
    safe_return_to,
    session_cookie,
)

ROLES = RoleMap(
    {
        "neorc/user": {"neorc/runs:read"},
        "neorc/worker": {"neorc/tasks:claim", "neorc/tasks:read"},
    }
)
CLAIM = "neorc/tasks:claim"


def test_an_unbound_grant_holds_on_every_resource_and_on_none() -> None:
    held = {"neorc/worker"}

    assert ROLES.decide(held, CLAIM, "queue-a") == Decision(True, "queue-a")
    assert ROLES.decide(held, CLAIM) == Decision(True, None)
    assert ROLES.decide(held, CLAIM, bound=True) == Decision(True, None)


def test_a_bound_grant_holds_on_its_resource_alone() -> None:
    held = {"neorc/worker:queue-a"}

    assert ROLES.decide(held, CLAIM, "queue-a").allowed
    assert not ROLES.decide(held, CLAIM, "queue-b").allowed
    assert not ROLES.decide(held, CLAIM).allowed


def test_a_bound_route_acts_on_the_grants_resource() -> None:
    assert ROLES.decide({"neorc/worker:queue-a"}, CLAIM, bound=True) == Decision(
        True, "queue-a"
    )
    # Two queues confine it to no one queue: the route must name one.
    two = {"neorc/worker:queue-a", "neorc/worker:queue-b"}
    assert not ROLES.decide(two, CLAIM, bound=True).allowed
    assert ROLES.decide(two, CLAIM, "queue-b").allowed


def test_unknown_roles_and_permissions_give_nothing() -> None:
    assert not ROLES.decide({"Everyone", "neorc/admin"}, "neorc/runs:read").allowed
    assert not ROLES.decide({"neorc/user"}, "neorc/runs:delete").allowed
    assert not ROLES.decide({"neorc/worker:"}, CLAIM, bound=True).allowed
    assert not ROLES.decide({"neorc/worker:"}, CLAIM, "").allowed


def test_a_role_is_declared_once() -> None:
    with pytest.raises(ValueError, match="twice"):
        RoleMap.merge({"neorc/user": set()}, {"neorc/user": set()})
    with pytest.raises(ValueError, match="role name"):
        RoleMap({"neorc/worker:queue-a": set()})


def test_a_component_holds_roles_of_its_own() -> None:
    Component("neorc", APIRouter(), {"neorc/user": frozenset({"neorc/runs:read"})})

    with pytest.raises(ValueError, match="must start with"):
        Component("neorc", APIRouter(), {"neorc/user": frozenset({"other/x:y"})})
    with pytest.raises(ValueError, match="application name"):
        Component("Neorc", APIRouter())


def provider(**changes: Any) -> Provider:
    fields: dict[str, Any] = {
        "id": "kc",
        "issuer": "https://kc.example.com/realms/apps",
        "client_id": "neorc",
    }
    return Provider(**{**fields, **changes})


def test_okta_groups_and_a_custom_claim() -> None:
    okta = provider(roles_claim="groups")
    custom = provider(roles_claim="https://example.com/roles")

    assert okta.roles_of({"groups": ["neorc/user", 3]}) == {"neorc/user"}
    assert custom.roles_of({"https://example.com/roles": "neorc/user"}) == {
        "neorc/user"
    }


def test_keycloak_realm_and_client_roles() -> None:
    keycloak = provider(
        roles_claim=("realm_access.roles", "resource_access.{client_id}.roles")
    )
    claims = {
        "realm_access": {"roles": ["neorc/user"]},
        "resource_access": {
            "neorc": {"roles": ["neorc/worker:queue-a"]},
            "other": {"roles": ["neorc/admin"]},
        },
    }

    assert keycloak.roles_of(claims) == {"neorc/user", "neorc/worker:queue-a"}
    assert keycloak.roles_of({"realm_access": "nope"}) == frozenset()


@pytest.mark.parametrize(
    ("claims", "kind"),
    [
        ({"sub": "0oa1", "cid": "0oa1"}, "service"),
        ({"sub": "ci", "client_id": "ci"}, "service"),
        (
            {"sub": "f3", "azp": "w", "preferred_username": "service-account-w"},
            "service",
        ),
        ({"sub": "00u1", "cid": "0oa1", "uid": "00u1"}, "person"),
        ({"sub": "f3", "azp": "neorc", "preferred_username": "ada"}, "person"),
    ],
)
def test_the_kind_of_a_bearer(claims: dict[str, Any], kind: str) -> None:
    assert kind_of(claims) == kind


TABLE: dict[str, Any] = {
    "public_url": "https://neorc.example.com",
    "session_secret_env": "NEORC_SESSION_SECRET",
    "providers": {
        "okta": {
            "issuer": "https://example.okta.com/oauth2/aus1",
            "client_id": "0oa1",
            "client_secret_env": "NEORC_OKTA_SECRET",
            "audience": "api://neorc",
            "roles_claim": "groups",
            "scopes": ["openid", "email", "profile", "groups"],
        }
    },
}
ENV = {"NEORC_SESSION_SECRET": "s" * 32, "NEORC_OKTA_SECRET": "okta"}


def test_the_configuration_is_read_from_a_toml_table() -> None:
    config = read_config(TABLE, ENV)

    (okta,) = config.providers
    assert okta.client_secret == "okta"
    assert okta.roles_claim == ("groups",)
    assert okta.audience == "api://neorc"
    assert config.session_hours == 12


@pytest.mark.parametrize(
    ("table", "env", "message"),
    [
        ({**TABLE, "allow": []}, ENV, "unknown keys allow"),
        (TABLE, {"NEORC_OKTA_SECRET": "x"}, "NEORC_SESSION_SECRET is not set"),
        (TABLE, {**ENV, "NEORC_SESSION_SECRET": "short"}, "32 characters"),
        ({**TABLE, "public_url": "https://neorc.example.com/app"}, ENV, "no path"),
    ],
)
def test_a_configuration_that_cannot_serve_is_refused(
    table: dict[str, Any], env: dict[str, str], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        read_config(table, env)


def test_two_providers_have_two_ids() -> None:
    with pytest.raises(ConfigError, match="same id"):
        Config("https://a.example.com", "s" * 32, (provider(), provider()))


def check(method: str = "POST", **changes: Any) -> str | None:
    request: dict[str, Any] = {
        "content_type": "application/json",
        "has_body": True,
        "fetch_site": "same-origin",
        "origin": "https://app.example.com",
        "bearer": False,
        "cookie": True,
        "public_url": "https://app.example.com",
    }
    refusal = check_request(method, **{**request, **changes})
    return None if refusal is None else refusal.error


def test_the_checks_on_a_request() -> None:
    assert check() is None
    assert check(bearer=True) == "TwoCredentials"
    assert check("GET", bearer=True) == "TwoCredentials"
    assert check(content_type="text/plain") == "UnsupportedMediaType"
    assert check(content_type="application/json; charset=utf-8") is None
    assert check(fetch_site="cross-site") == "CrossSite"
    assert check(fetch_site="same-site") == "CrossSite"
    assert check(origin="https://evil.example.com") == "CrossOrigin"
    assert check(origin=None) == "CrossOrigin"
    assert check(origin=None, cookie=False, bearer=True) is None
    assert check("DELETE", content_type=None, has_body=False) is None
    assert check("GET", content_type=None, origin=None) is None


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ("/ui/#/runs?x=1", "/ui/#/runs?x=1"),
        (None, "/"),
        ("https://evil.example.com/", "/"),
        ("//evil.example.com", "/"),
        ("/\\evil.example.com", "/"),
        ("/a\tb", "/"),
        ("/" + "a" * 2048, "/"),
    ],
)
def test_a_sign_in_returns_to_a_path_of_this_origin(
    value: str | None, kept: str
) -> None:
    assert safe_return_to(value) == kept


def test_the_session_cookie_on_https_and_on_loopback() -> None:
    assert session_cookie("https://app.example.com") == (
        "__Host-oneberth_session",
        True,
    )
    assert session_cookie("http://127.0.0.1:8080") == ("oneberth_session_8080", False)
    assert session_cookie("http://app.example.com") == ("__Host-oneberth_session", True)
