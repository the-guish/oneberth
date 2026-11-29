# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The configuration: what is read, and what stops the application at start."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from oneberth_access import (
    Access,
    Application,
    Call,
    Config,
    ConfigError,
    IdentityProvider,
    Roles,
    load_config,
    read_config,
)
from oneberth_access._checks import cookie_names, safe_return_to

ENV = {
    "APP_SESSION": "s" * 32,
    "APP_CLIENT": "client secret",
    "APP_NOTES": "n" * 32,
    "APP_MAIL": "m" * 32,
    "APP_TODO": "t" * 32,
}
IDENTITY_PROVIDER: dict[str, Any] = {
    "issuer": "https://example.okta.com/oauth2/aus1",
    "client_id": "0oa1",
    "client_secret_env": "APP_CLIENT",
}
TABLE: dict[str, Any] = {
    "public_url": "https://Orders.example.com/",
    "session_secret_env": "APP_SESSION",
    "identity_provider": IDENTITY_PROVIDER,
}


def changed(**changes: Any) -> dict[str, Any]:
    table = TABLE | changes
    return {k: v for k, v in table.items() if v is not None}


def idp_changed(**changes: Any) -> dict[str, Any]:
    entry = IDENTITY_PROVIDER | changes
    return TABLE | {"identity_provider": {k: v for k, v in entry.items() if v}}


def identity_provider(**changes: Any) -> IdentityProvider:
    settings: dict[str, Any] = {
        "issuer": "https://idp.example.com/realms/a",
        "client_id": "orders",
        "client_secret": "secret",
    }
    return IdentityProvider(**(settings | changes))


def test_reads_a_table() -> None:
    config = read_config(TABLE, environ=ENV)

    assert config.public_url == "https://orders.example.com"
    assert config.session_secret == "s" * 32
    assert (config.session_hours, config.recheck_minutes) == (8, 5)
    assert config.roles == Roles()
    assert config.identity_provider == IdentityProvider(
        issuer="https://example.okta.com/oauth2/aus1",
        client_id="0oa1",
        client_secret="client secret",
        groups_claim="groups",
        scopes=("openid", "profile", "email"),
    )


def test_reads_the_optional_keys() -> None:
    table = changed(session_hours=1, recheck_minutes=2) | {
        "identity_provider": IDENTITY_PROVIDER
        | {
            "groups_claim": "realm_access.roles",
            "scopes": ["openid", "profile", "email", "groups", "offline_access"],
        }
    }

    config = read_config(table, environ=ENV)

    assert (config.session_hours, config.recheck_minutes) == (1, 2)
    assert config.identity_provider.groups_claim == "realm_access.roles"
    assert "offline_access" in config.identity_provider.scopes


def test_reads_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "oneberth.toml").write_text(
        'public_url = "http://localhost:8010"\n'
        'session_secret_env = "APP_SESSION"\n'
        "session_hours = 8\n"
        "recheck_minutes = 5\n"
        "\n"
        "[identity_provider]\n"
        'issuer = "http://localhost:8080/realms/examples"\n'
        'client_id = "todo"\n'
        'client_secret_env = "APP_CLIENT"\n'
        'groups_claim = "groups"\n'
        'scopes = ["openid", "profile", "email"]\n'
    )

    config = load_config(tmp_path / "oneberth.toml")

    assert config.public_url == "http://localhost:8010"
    assert config.identity_provider.client_id == "todo"
    assert Access.from_file(tmp_path / "oneberth.toml").config == config


def test_the_roles_file_is_found_next_to_the_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "roles.toml").write_text(
        '[roles.user]\npermissions = ["own:read"]\ngroups = ["staff"]\n'
    )
    (tmp_path / "app" / "oneberth.toml").write_text(
        'public_url = "http://localhost:8010"\n'
        'session_secret_env = "APP_SESSION"\n'
        'roles = "roles.toml"\n'
        "[identity_provider]\n"
        'issuer = "http://localhost:8080/realms/examples"\n'
        'client_id = "todo"\n'
        'client_secret_env = "APP_CLIENT"\n'
    )
    monkeypatch.chdir(tmp_path)

    config = Access.from_file("app/oneberth.toml").config

    assert config.roles.roles_of(["staff"]) == {"user"}
    assert config.roles.permissions == {"own:read"}


def test_read_config_finds_the_roles_file_under_base(tmp_path: Path) -> None:
    (tmp_path / "roles.toml").write_text('default_role = "user"\n[roles.user]\n')

    config = read_config(changed(roles="roles.toml"), base=tmp_path, environ=ENV)

    assert config.roles.roles_of([]) == {"user"}


@pytest.mark.parametrize("roles", [7, "", ["roles.toml"]])
def test_refuses_a_roles_key_that_is_no_path(roles: object) -> None:
    with pytest.raises(ConfigError, match="roles is the path of a file"):
        read_config(changed(roles=roles), environ=ENV)


def test_refuses_a_roles_file_it_cannot_read(tmp_path: Path) -> None:
    (tmp_path / "roles.toml").write_text('[roles.user]\ncolour = "red"\n')

    with pytest.raises(ConfigError, match=r"missing\.toml"):
        read_config(changed(roles="missing.toml"), base=tmp_path, environ=ENV)
    with pytest.raises(ConfigError, match=r"roles\.toml: role 'user': unknown keys"):
        read_config(changed(roles="roles.toml"), base=tmp_path, environ=ENV)


def test_reads_the_shell_and_the_application(tmp_path: Path) -> None:
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "icon.svg").write_text("<svg/>")
    table = changed(
        shell="http://LOCALHOST:8000/",
        application={"title": "To-do", "icon": "ui/icon.svg"},
    )

    config = read_config(table, base=tmp_path, environ=ENV)

    assert config.shell == "http://localhost:8000"
    assert config.application == Application(
        title="To-do", icon=tmp_path / "ui" / "icon.svg"
    )


def test_the_shell_and_the_application_are_optional() -> None:
    config = read_config(TABLE, environ=ENV)

    assert config.shell is None
    assert config.application == Application(title=None, icon=None)


def test_refuses_an_icon_that_is_no_image(tmp_path: Path) -> None:
    (tmp_path / "icon.txt").write_text("an icon")

    with pytest.raises(ConfigError, match=r"icon\.txt is not an image"):
        read_config(
            changed(application={"icon": "icon.txt"}), base=tmp_path, environ=ENV
        )
    with pytest.raises(ConfigError, match="is not a file"):
        read_config(changed(application={"icon": "."}), base=tmp_path, environ=ENV)


def test_reads_the_callers_and_the_calls() -> None:
    table = changed(
        callers={
            "notes-app": {"secret_env": "APP_NOTES"},
            "mail-app": {"secret_env": "APP_MAIL"},
        },
        calls={"todo": {"url": "http://LOCALHOST:8010/", "secret_env": "APP_TODO"}},
    )

    config = read_config(table, environ=ENV)

    assert config.callers == {"notes-app": "n" * 32, "mail-app": "m" * 32}
    assert config.calls == {"todo": Call(url="http://localhost:8010", secret="t" * 32)}


def test_the_callers_and_the_calls_are_optional() -> None:
    config = read_config(TABLE, environ=ENV)

    assert config.callers == {}
    assert config.calls == {}


def test_refuses_a_file_it_cannot_read(tmp_path: Path) -> None:
    (tmp_path / "broken.toml").write_text("public_url = ")

    with pytest.raises(ConfigError, match=r"missing\.toml"):
        load_config(tmp_path / "missing.toml")
    with pytest.raises(ConfigError, match=r"broken\.toml"):
        load_config(tmp_path / "broken.toml")


def test_the_groups_are_found_at_one_path() -> None:
    claims = {
        "groups": ["a", "b", 7, ""],
        "role": "single",
        "realm_access": {"roles": ["realm"]},
        "resource_access": {"orders": {"roles": ["client"]}, "other": {"roles": ["x"]}},
        "https://example.com/groups": ["by-url"],
    }

    def found(path: str) -> frozenset[str]:
        return identity_provider(groups_claim=path).groups_of(claims)

    assert found("groups") == {"a", "b"}
    assert found("role") == {"single"}
    assert found("realm_access.roles") == {"realm"}
    assert found("resource_access.orders.roles") == {"client"}
    assert found("https://example.com/groups") == {"by-url"}
    assert found("missing.path") == frozenset()
    assert found("groups.deeper") == frozenset()


@pytest.mark.parametrize(
    ("table", "why"),
    [
        (changed(colour="red"), "unknown keys colour"),
        (changed(application={"colour": "red"}), "application: unknown keys colour"),
        (changed(application="To-do"), "application is a table"),
        (changed(application={"title": ""}), "title is a non-empty string"),
        (changed(application={"title": 7}), "title is a non-empty string"),
        (changed(application={"icon": ""}), "icon is the path of a file"),
        (changed(application={"icon": "missing.svg"}), r"icon missing\.svg is not"),
        (changed(shell="http://shell.example.com"), "shell"),
        (changed(shell="https://shell.example.com/rail"), "shell"),
        (changed(shell=["https://shell.example.com"]), "shell is an origin"),
        (changed(providers={}), "unknown keys providers"),
        (idp_changed(audience="api://orders"), "identity provider: unknown keys"),
        (changed(identity_provider=None), r"no \[identity_provider\] table"),
        (changed(identity_provider="okta"), r"no \[identity_provider\] table"),
        (changed(public_url="https://orders.example.com/app"), "public_url"),
        (changed(public_url="http://orders.example.com"), "public_url"),
        (changed(public_url="orders.example.com"), "public_url"),
        (changed(public_url="https://user@orders.example.com"), "public_url"),
        (changed(session_secret_env="APP_MISSING"), "APP_MISSING is not set"),
        (changed(session_secret_env=None), "names no session_secret_env"),
        (changed(session_secret_env="APP_SHORT"), "session secret has 32 characters"),
        (changed(session_hours=0), "positive"),
        (changed(recheck_minutes=-1), "positive"),
        (changed(session_hours="long"), "the configuration: "),
        (idp_changed(client_secret_env=None), "names no client_secret_env"),
        (idp_changed(client_secret_env="APP_MISSING"), "APP_MISSING is not set"),
        (idp_changed(client_id=None), "needs a client_id and a client secret"),
        (idp_changed(issuer=None), "issuer"),
        (idp_changed(groups_claim=["groups"]), "groups_claim is a string"),
        (idp_changed(scopes="openid"), "scopes is a list"),
        (changed(callers=[]), "callers is a table of tables"),
        (changed(callers={"notes-app": "APP_NOTES"}), r"callers\.notes-app is not"),
        (
            changed(callers={"notes-app": {"secret": "x"}}),
            r"callers\.notes-app: unknown keys secret",
        ),
        (changed(callers={"notes-app": {}}), "caller 'notes-app' names no secret_env"),
        (
            changed(callers={"notes-app": {"secret_env": "APP_MISSING"}}),
            "APP_MISSING is not set",
        ),
        (
            changed(callers={"notes-app": {"secret_env": "APP_SHORT"}}),
            "caller 'notes-app': its secret has 32 characters",
        ),
        (
            changed(
                callers={
                    "notes-app": {"secret_env": "APP_NOTES"},
                    "mail-app": {"secret_env": "APP_NOTES"},
                }
            ),
            "two callers share a secret",
        ),
        (changed(calls={"todo": "http://localhost:8010"}), r"calls\.todo is not"),
        (
            changed(calls={"todo": {"url": "http://localhost:8010"}}),
            "call 'todo' names no secret_env",
        ),
        (
            changed(calls={"todo": {"url": "x", "secret_env": "APP_TODO", "y": 1}}),
            r"calls\.todo: unknown keys y",
        ),
        (
            changed(calls={"todo": {"secret_env": "APP_TODO"}}),
            "call 'todo': a call's url '' is not",
        ),
        (
            changed(
                calls={
                    "todo": {"url": "http://todo.example.com", "secret_env": "APP_TODO"}
                }
            ),
            "call 'todo': a call's url",
        ),
        (
            changed(
                calls={
                    "todo": {
                        "url": "https://todo.example.com/api",
                        "secret_env": "APP_TODO",
                    }
                }
            ),
            "call 'todo': a call's url",
        ),
        (
            changed(calls={"todo": {"url": 7, "secret_env": "APP_TODO"}}),
            "call 'todo': a call: url is an origin",
        ),
        (
            changed(
                calls={
                    "todo": {
                        "url": "https://todo.example.com",
                        "secret_env": "APP_SHORT",
                    }
                }
            ),
            "call 'todo': a call's secret has 32 characters",
        ),
    ],
)
def test_refuses_a_configuration_that_cannot_serve(
    table: dict[str, Any], why: str
) -> None:
    with pytest.raises(ConfigError, match=why):
        read_config(table, environ=ENV | {"APP_SHORT": "short"})


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"issuer": "http://idp.example.com/realms/a"}, "issuer"),
        ({"issuer": "https://idp.example.com/realms/a?x=1"}, "issuer"),
        ({"issuer": ""}, "issuer"),
        ({"client_id": ""}, "a client_id and a client secret"),
        ({"client_secret": ""}, "a client_id and a client secret"),
        ({"groups_claim": ""}, "needs a groups_claim"),
        ({"scopes": "openid"}, "scopes a list"),
        ({"scopes": ("profile",)}, "need 'openid'"),
    ],
)
def test_refuses_an_identity_provider_that_cannot_serve(
    changes: dict[str, Any], why: str
) -> None:
    with pytest.raises(ConfigError, match=why):
        identity_provider(**changes)


def test_a_config_needs_an_identity_provider() -> None:
    with pytest.raises(ConfigError, match="names no identity provider"):
        Config(
            public_url="https://orders.example.com",
            identity_provider=None,  # type: ignore[arg-type]
            session_secret="s" * 32,
        )


def test_a_loopback_identity_provider_may_speak_http() -> None:
    assert identity_provider(issuer="http://localhost:8080/realms/a").metadata_url == (
        "http://localhost:8080/realms/a/.well-known/openid-configuration"
    )
    assert identity_provider(issuer="http://127.0.0.1:8080/realms/a")
    assert identity_provider(issuer="http://[::1]:8080/realms/a")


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
