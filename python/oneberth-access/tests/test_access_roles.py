# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The roles file: how it is read, what it refuses, and what ``Roles`` answers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from oneberth_access import ConfigError, Role, Roles, load_roles, read_roles

TABLE: dict[str, Any] = {
    "default_role": "user",
    "roles": {
        "user": {"permissions": ["own:read", "own:write"], "groups": ["todo-users"]},
        "manager": {"permissions": ["all:read"], "groups": ["todo-managers"]},
        "auditor": {"permissions": ["all:read", "log:read"], "groups": ["audit"]},
    },
}


@pytest.fixture
def roles() -> Roles:
    return read_roles(TABLE)


def test_reads_the_roles_their_permissions_and_their_groups(roles: Roles) -> None:
    assert roles.default_role == "user"
    assert roles.names == {"user", "manager", "auditor"}
    assert Role("manager", frozenset({"all:read"}), frozenset({"todo-managers"})) in (
        roles.roles
    )


def test_a_role_without_permissions_or_groups_has_none() -> None:
    roles = read_roles({"roles": {"guest": {}}})

    assert roles.roles == (Role("guest"),)
    assert roles.default_role is None
    assert roles.permissions == frozenset()


def test_reads_a_file(tmp_path: Path) -> None:
    file = tmp_path / "roles.toml"
    file.write_text(
        'default_role = "user"\n'
        "[roles.user]\n"
        'permissions = ["own:read"]\n'
        "[roles.manager]\n"
        'permissions = ["all:read"]\n'
        'groups = ["managers"]\n'
    )

    roles = load_roles(file)

    assert roles.roles_of([]) == {"user"}
    assert roles.roles_of(["managers"]) == {"user", "manager"}


def test_no_roles_hold_nothing() -> None:
    for roles in (Roles(), read_roles({})):
        assert roles.names == frozenset()
        assert roles.roles_of(["anything"]) == frozenset()
        assert roles.permissions_of(["user"]) == frozenset()
        assert roles.named_groups(["anything"]) == frozenset()
        assert roles.permissions == frozenset()


def test_a_group_gives_each_role_that_names_it() -> None:
    roles = read_roles(
        {
            "roles": {
                "viewer": {"permissions": ["read"], "groups": ["staff", "viewers"]},
                "editor": {"permissions": ["write"], "groups": ["staff"]},
                "admin": {"permissions": ["admin"], "groups": ["admins"]},
            }
        }
    )

    assert roles.roles_of(["staff"]) == {"viewer", "editor"}
    assert roles.roles_of(["viewers", "other"]) == {"viewer"}
    assert roles.roles_of(["other"]) == frozenset()


def test_every_signed_in_person_holds_the_default_role(roles: Roles) -> None:
    assert roles.roles_of([]) == {"user"}
    assert roles.roles_of(["todo-managers"]) == {"user", "manager"}


def test_the_permissions_of_roles_are_those_of_each(roles: Roles) -> None:
    assert roles.permissions_of(["user"]) == {"own:read", "own:write"}
    assert roles.permissions_of(["manager", "auditor"]) == {"all:read", "log:read"}
    assert roles.permissions_of(["nobody"]) == frozenset()


def test_a_role_inherits_nothing(roles: Roles) -> None:
    assert roles.permissions_of(["manager"]) == {"all:read"}


def test_a_calling_application_holds_each_role_that_lists_it() -> None:
    roles = read_roles(
        {
            "default_role": "user",
            "roles": {
                "user": {"permissions": ["own:read", "own:add", "own:write"]},
                "notes-application": {
                    "permissions": ["own:add"],
                    "applications": ["notes-app"],
                },
                "reminder": {
                    "permissions": ["all:remind"],
                    "groups": ["staff"],
                    "applications": ["notes-app", "mail-app"],
                },
            },
        }
    )

    assert roles.roles_of_application("notes-app") == {
        "notes-application",
        "reminder",
    }
    assert roles.roles_of_application("mail-app") == {"reminder"}
    assert roles.roles_of_application("other-app") == frozenset()
    assert roles.roles_of(["staff"]) == {"user", "reminder"}
    assert (
        Role(
            "notes-application",
            frozenset({"own:add"}),
            applications=frozenset({"notes-app"}),
        )
        in roles.roles
    )


def test_the_named_groups_are_those_that_give_a_role(roles: Roles) -> None:
    named = roles.named_groups(["todo-users", "audit", "Everyone", "other-app"])

    assert named == {"todo-users", "audit"}


def test_the_permissions_are_every_permission_of_the_file(roles: Roles) -> None:
    assert roles.permissions == {"own:read", "own:write", "all:read", "log:read"}


def test_roles_are_a_hashable_value(roles: Roles) -> None:
    assert hash(roles) == hash(read_roles(TABLE))
    assert roles == read_roles(TABLE)


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ({"role": {}}, "the roles: unknown keys role"),
        ({"roles": []}, "roles is a table of roles"),
        ({"roles": {"user": []}}, "role 'user' is not a table"),
        ({"roles": {"": {}}}, "a role has an empty name"),
        (
            {"roles": {"user": {"permission": ["a"]}}},
            "role 'user': unknown keys permission",
        ),
        (
            {"roles": {"user": {"permissions": "own:read"}}},
            "role 'user': permissions is a list of non-empty strings",
        ),
        (
            {"roles": {"user": {"permissions": [""]}}},
            "role 'user': permissions is a list of non-empty strings",
        ),
        (
            {"roles": {"user": {"groups": [7]}}},
            "role 'user': groups is a list of non-empty strings",
        ),
        (
            {"roles": {"user": {"applications": "notes-app"}}},
            "role 'user': applications is a list of non-empty strings",
        ),
        (
            {"roles": {"user": {"applications": [""]}}},
            "role 'user': applications is a list of non-empty strings",
        ),
        (
            {"default_role": "admin", "roles": {"user": {}}},
            "default_role 'admin' is not a role",
        ),
        ({"default_role": 1, "roles": {"user": {}}}, "default_role 1 is not a role"),
    ],
)
def test_refuses_a_roles_file_that_cannot_serve(
    table: dict[str, Any], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        read_roles(table)


def test_an_error_names_the_file_and_the_role(tmp_path: Path) -> None:
    file = tmp_path / "roles.toml"
    file.write_text('[roles.manager]\npermissions = ["all:read"]\ngroup = ["x"]\n')

    with pytest.raises(ConfigError) as error:
        load_roles(file)

    assert str(error.value) == f"{file}: role 'manager': unknown keys group"


def test_refuses_a_file_it_cannot_read(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"missing\.toml"):
        load_roles(tmp_path / "missing.toml")
    broken = tmp_path / "broken.toml"
    broken.write_text("[roles.user\n")
    with pytest.raises(ConfigError, match=r"broken\.toml"):
        load_roles(broken)


def test_a_default_role_names_a_role_of_the_value() -> None:
    with pytest.raises(ConfigError, match="default_role 'admin' is not a role"):
        Roles((Role("user"),), default_role="admin")
    with pytest.raises(ConfigError, match="a role is named twice"):
        Roles((Role("user"), Role("user")))
