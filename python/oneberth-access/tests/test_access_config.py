# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The configuration: what is read, and what stops the application at start."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from oneberth_access import (
    Access,
    Config,
    ConfigError,
    Provider,
    load_config,
    read_config,
)
from oneberth_access._checks import cookie_names, safe_return_to

ENV = {"APP_SESSION": "s" * 32, "APP_OKTA": "okta secret", "APP_KEYCLOAK": "kc secret"}
TABLE: dict[str, Any] = {
    "public_url": "https://Orders.example.com/",
    "policy": "policy.csv",
    "session_secret_env": "APP_SESSION",
    "providers": {
        "okta": {
            "title": "Okta",
            "issuer": "https://example.okta.com/oauth2/aus1",
            "client_id": "0oa1",
            "client_secret_env": "APP_OKTA",
            "audience": "api://orders",
            "scopes": ["openid", "profile", "email", "groups", "offline_access"],
        },
        "keycloak": {
            "issuer": "https://keycloak.example.com/realms/apps",
            "client_id": "orders",
            "client_secret_env": "APP_KEYCLOAK",
            "roles_claim": ["realm_access.roles", "resource_access.{client_id}.roles"],
        },
    },
}


def changed(**changes: Any) -> dict[str, Any]:
    return TABLE | changes


def provider(**changes: Any) -> Provider:
    settings: dict[str, Any] = {
        "id": "idp",
        "issuer": "https://idp.example.com/realms/a",
        "audience": "api://orders",
    }
    return Provider(**(settings | changes))


def test_reads_a_table() -> None:
    config = read_config(TABLE, base=Path("/etc/orders"), environ=ENV)

    assert config.public_url == "https://orders.example.com"
    assert config.policy == Path("/etc/orders/policy.csv")
    assert config.session_secret == "s" * 32
    assert (config.session_hours, config.recheck_minutes) == (8, 5)
    okta, keycloak = config.providers
    assert (okta.id, okta.title, okta.client_secret) == ("okta", "Okta", "okta secret")
    assert okta.roles_claim == ("groups",)
    assert "offline_access" in okta.scopes
    assert keycloak.audience is None
    assert keycloak.signs_in
    assert config.provider("keycloak") is keycloak
    assert config.provider("nobody") is None


def test_reads_a_file_with_the_policy_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "policy.csv").write_text("p, viewer, orders, read\n")
    (tmp_path / "access.toml").write_text(
        'public_url = "http://localhost:8000"\n'
        'policy = "policy.csv"\n'
        'local_roles = ["viewer"]\n'
    )

    config = load_config(tmp_path / "access.toml")

    assert config.policy == tmp_path / "policy.csv"
    assert config.local
    assert Access.from_file(tmp_path / "access.toml").policy.allows(
        ["viewer"], "orders", "read"
    )


def test_refuses_a_file_it_cannot_read(tmp_path: Path) -> None:
    (tmp_path / "broken.toml").write_text("public_url = ")

    with pytest.raises(ConfigError, match=r"missing\.toml"):
        load_config(tmp_path / "missing.toml")
    with pytest.raises(ConfigError, match=r"broken\.toml"):
        load_config(tmp_path / "broken.toml")


def test_the_roles_of_a_token_are_found_at_every_path() -> None:
    claims = {
        "groups": ["a", "b", 7, ""],
        "role": "single",
        "realm_access": {"roles": ["realm"]},
        "resource_access": {"orders": {"roles": ["client"]}, "other": {"roles": ["x"]}},
        "https://example.com/roles": ["by-url"],
    }
    paths = (
        "groups",
        "role",
        "realm_access.roles",
        "resource_access.{client_id}.roles",
        "https://example.com/roles",
        "missing.path",
        "groups.deeper",
    )

    found = provider(client_id="orders", client_secret="s", roles_claim=paths).roles_of(
        claims
    )

    assert found == {"a", "b", "single", "realm", "client", "by-url"}


@pytest.mark.parametrize(
    ("table", "why"),
    [
        (changed(colour="red"), "unknown keys colour"),
        (
            changed(providers={"okta": {"issuer": "https://a.example", "flow": "x"}}),
            "flow",
        ),
        (changed(public_url="https://orders.example.com/app"), "public_url"),
        (changed(public_url="http://orders.example.com"), "public_url"),
        (changed(public_url="orders.example.com"), "public_url"),
        (changed(public_url="https://user@orders.example.com"), "public_url"),
        (changed(session_secret_env="APP_MISSING"), "APP_MISSING is not set"),
        (changed(session_secret_env=None), "session secret has 32 characters"),
        (changed(providers={}), "no provider"),
        (changed(session_hours=0), "positive"),
        (changed(recheck_minutes=-1), "positive"),
        (changed(local_roles=["viewer"]), "do not go together"),
        (changed(local_roles=["viewer"], providers={}), "loopback"),
        ({k: v for k, v in TABLE.items() if k != "policy"}, "no policy file"),
    ],
)
def test_refuses_a_configuration_that_cannot_serve(
    table: dict[str, Any], why: str
) -> None:
    table = {k: v for k, v in table.items() if v is not None}

    with pytest.raises(ConfigError, match=why):
        read_config(table, environ=ENV | {"APP_SHORT": "short"})


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"id": "Okta!"}, "not a provider id"),
        ({"issuer": "http://idp.example.com/realms/a"}, "issuer"),
        ({"issuer": "https://idp.example.com/realms/a?x=1"}, "issuer"),
        ({"issuer": ""}, "issuer"),
        ({"client_id": "orders"}, "a client_id and a client secret"),
        ({"client_secret": "s"}, "a client_id and a client secret"),
        ({"audience": None}, "needs a client, an audience, or both"),
        ({"roles_claim": ()}, "needs a roles_claim"),
        ({"roles_claim": "groups"}, "are lists"),
        ({"scopes": ("profile",)}, "need 'openid'"),
    ],
)
def test_refuses_a_provider_that_cannot_serve(
    changes: dict[str, Any], why: str
) -> None:
    with pytest.raises(ConfigError, match=why):
        provider(**changes)


def test_two_providers_differ_by_id_and_by_issuer(tmp_path: Path) -> None:
    for other in (provider(), provider(id="other")):
        with pytest.raises(ConfigError, match="two providers have the same"):
            Config(
                public_url="https://orders.example.com",
                policy=tmp_path / "policy.csv",
                providers=(provider(), other),
            )


def test_a_loopback_provider_may_speak_http() -> None:
    assert provider(issuer="http://localhost:8080/realms/a").metadata_url == (
        "http://localhost:8080/realms/a/.well-known/openid-configuration"
    )
    assert provider(issuer="http://127.0.0.1:8080/realms/a")
    assert provider(issuer="http://[::1]:8080/realms/a")


def test_the_cookies_of_https_carry_the_prefix_and_those_of_loopback_the_port() -> None:
    assert cookie_names("https://orders.example.com") == (
        "__Host-Http-oneberth_access",
        "__Host-Http-oneberth_access_login",
        True,
    )
    assert cookie_names("http://localhost:8000") == (
        "oneberth_access_8000",
        "oneberth_access_login_8000",
        False,
    )
    assert cookie_names("http://localhost")[0] == "oneberth_access_80"


@pytest.mark.parametrize(
    "value", ["/", "/app", "/app?tab=2#top", "/a/b/c", "/" + "a" * 2000]
)
def test_a_path_of_this_origin_is_a_place_to_return_to(value: str) -> None:
    assert safe_return_to(value) == value


@pytest.mark.parametrize(
    "value",
    [
        None,
        7,
        "",
        "app",
        "https://evil.example",
        "//evil.example",
        "/\\evil",
        "/a b",
        "/a\nb",
        "/" + "a" * 2048,
    ],
)
def test_anything_else_returns_to_the_root(value: object) -> None:
    assert safe_return_to(value) == "/"
