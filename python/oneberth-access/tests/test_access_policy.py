# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The policy file: what is read, what is refused, and what Casbin decides."""

from __future__ import annotations

from pathlib import Path

import pytest

from oneberth_access import Policy

CONFORMANCE = Path(__file__).parent.parent / "conformance"
CASES = [
    line.split(",")
    for line in (CONFORMANCE / "cases.csv").read_text("utf-8").splitlines()[1:]
]

PLAIN = """\
p, viewer, orders, read
p, editor, orders, write
g, editor, viewer
g, orders-editors, editor
"""


def policy(tmp_path: Path, text: str) -> Policy:
    path = tmp_path / "policy.csv"
    path.write_bytes(text.encode("utf-8"))
    return Policy(path)


@pytest.mark.parametrize(("roles", "resource", "action", "allowed"), CASES)
def test_the_conformance_table(
    roles: str, resource: str, action: str, allowed: str
) -> None:
    held = [role for role in roles.split("|") if role]

    answer = Policy(CONFORMANCE / "policy.csv").allows(held, resource, action)

    assert answer is (allowed == "true")


def test_a_group_holds_what_its_roles_hold(tmp_path: Path) -> None:
    rules = policy(tmp_path, PLAIN)

    assert rules.allows(["orders-editors"], "orders", "write")
    assert rules.allows(["orders-editors"], "orders", "read")
    assert not rules.allows(["viewer"], "orders", "write")
    assert rules.grants(["orders-editors"]) == [("orders", "read"), ("orders", "write")]
    assert rules.grants(["stranger"]) == []


def test_only_the_roles_the_policy_names_are_known(tmp_path: Path) -> None:
    rules = policy(tmp_path, PLAIN)

    assert rules.known(["viewer", "Everyone", "orders-editors"]) == {
        "viewer",
        "orders-editors",
    }


@pytest.mark.parametrize(
    "text",
    [
        PLAIN.replace("\n", "\r\n"),
        "\ufeff" + PLAIN,
        PLAIN.replace(", ", ","),
        "# a comment\n\n" + PLAIN,
        PLAIN + PLAIN,
    ],
    ids=["windows line ends", "byte-order mark", "no spaces", "comments", "repeats"],
)
def test_reads_the_same_rules_however_the_file_is_written(
    tmp_path: Path, text: str
) -> None:
    rules = policy(tmp_path, text)

    assert rules.grants(["orders-editors"]) == [("orders", "read"), ("orders", "write")]


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ("p, viewer, orders, read, allow", "expected"),
        ("p, viewer, orders", "expected"),
        ("p, viewer, , read", "expected"),
        ("g, a, b, c", "expected"),
        ("p2, viewer, orders, read", "expected"),
        ("viewer may read orders", "expected"),
        ("p, viewer, orders, read # everyone", "a comment takes a line of its own"),
        ("p, viewer, orders\tall, read", "does not print"),
        ("g, *, viewer", r"'\*' stands for a resource or an action"),
        ("g, viewer, *", r"'\*' stands for a resource or an action"),
        ("p, *, orders, read", r"'\*' stands for a resource or an action"),
    ],
)
def test_refuses_a_line_of_another_shape(tmp_path: Path, line: str, why: str) -> None:
    with pytest.raises(ValueError, match=rf"policy\.csv:5: .*{why}"):
        policy(tmp_path, PLAIN + line + "\n")


@pytest.mark.parametrize(
    "separator", ["\u2028", "\u2029", "\x0b", "\x0c", "\x1c", "\x85"]
)
def test_refuses_a_rule_hidden_in_a_comment(tmp_path: Path, separator: str) -> None:
    hidden = f"# a note for reviewers{separator}p, intruder, orders, write\n"

    with pytest.raises(
        ValueError, match=r"policy\.csv:1: a character that does not print"
    ):
        policy(tmp_path, hidden + PLAIN)


def test_refuses_a_file_it_cannot_read(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"policy file .*missing\.csv"):
        Policy(tmp_path / "missing.csv")
    (tmp_path / "latin.csv").write_bytes("p, café, orders, read\n".encode("latin-1"))
    with pytest.raises(ValueError, match=r"policy file .*latin\.csv"):
        Policy(tmp_path / "latin.csv")


def test_an_empty_policy_allows_nothing(tmp_path: Path) -> None:
    assert not policy(tmp_path, "").allows(["viewer"], "orders", "read")


def chain(length: int) -> str:
    return "p, r0, orders, read\n" + "".join(
        f"g, r{i + 1}, r{i}\n" for i in range(length)
    )


def test_follows_a_chain_of_roles_as_far_as_casbin_does(tmp_path: Path) -> None:
    assert policy(tmp_path, chain(9)).allows(["r9"], "orders", "read")


def test_refuses_a_chain_of_roles_longer_than_casbin_follows(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="'r10' starts a chain of roles longer"):
        policy(tmp_path, chain(10))
