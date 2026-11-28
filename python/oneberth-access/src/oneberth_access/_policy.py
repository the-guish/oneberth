# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The application's roles and permissions, from a Casbin policy file.

Casbin decides. The file is read here, and more strictly than Casbin reads it:
a line Casbin would skip or read otherwise than it looks stops the application.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from functools import lru_cache
from importlib import resources
from pathlib import Path

import casbin

ANY = "*"
_SHAPES = {"p": 3, "g": 2}
_EXPECTED = "'p, role, resource, action' or 'g, member, role'"


def read_rules(path: Path) -> dict[str, list[tuple[str, ...]]]:
    """The rules of a policy file, or ``ValueError`` with the file and the line.

    A comment takes a line of its own. A name holds any printing character but
    a comma. A line ends at a newline alone: Python would end one at a dozen
    other characters, and a rule after one of them hides in a comment.
    """
    rules: dict[str, list[tuple[str, ...]]] = {"p": [], "g": []}
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, ValueError) as error:
        raise ValueError(f"policy file {path}: {error}") from None
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.strip()
        if not line.isprintable():
            raise ValueError(f"{path}:{number}: a character that does not print")
        if not line or line.startswith("#"):
            continue
        kind, *names = (field.strip() for field in line.split(","))
        if _SHAPES.get(kind) != len(names) or not all(names):
            raise ValueError(f"{path}:{number}: expected {_EXPECTED}, got {line!r}")
        if any(" #" in name for name in names):
            raise ValueError(f"{path}:{number}: a comment takes a line of its own")
        if (kind == "g" and ANY in names) or (kind == "p" and names[0] == ANY):
            raise ValueError(f"{path}:{number}: '*' stands for a resource or an action")
        if tuple(names) not in rules[kind]:
            rules[kind].append(tuple(names))
    return rules


class Policy:
    """What each role may do. Read once, and safe to share across threads."""

    def __init__(self, path: Path) -> None:
        rules = read_rules(path)
        model = casbin.Model()
        text = resources.files(__package__).joinpath("model.conf").read_text("utf-8")
        model.load_model_from_text(text)
        self._enforcer = casbin.Enforcer(model)
        self._enforcer.add_policies([list(rule) for rule in rules["p"]])
        self._enforcer.add_grouping_policies([list(rule) for rule in rules["g"]])
        self._lock = threading.Lock()
        # The policy never changes after it is read: a decision is worked out once.
        self._decide = lru_cache(maxsize=4096)(self._enforce)

        holds: dict[str, set[str]] = {}
        for member, role in rules["g"]:
            holds.setdefault(member, set()).add(role)
        subjects = {rule[0] for rule in rules["p"]} | {n for g in rules["g"] for n in g}
        self._grants: dict[str, frozenset[tuple[str, str]]] = {}
        for subject in subjects:
            reached, queue = {subject}, [subject]
            while queue:
                for role in holds.get(queue.pop(), ()):
                    if role not in reached:
                        reached.add(role)
                        queue.append(role)
            grants = frozenset(
                (o, a) for holder, o, a in rules["p"] if holder in reached
            )
            # Casbin follows a chain of roles for ten levels, then answers no. A
            # file that reads as a permission and decides as a refusal is refused.
            for resource, action in grants:
                if not self._enforce(subject, resource, action):
                    raise ValueError(
                        f"policy file {path}: {subject!r} starts a chain of roles "
                        "longer than Casbin follows"
                    )
            self._grants[subject] = grants

    def known(self, roles: Iterable[str]) -> frozenset[str]:
        """The roles the policy names. Any other role gives nothing."""
        return frozenset(self._grants).intersection(roles)

    def allows(self, roles: Iterable[str], resource: str, action: str) -> bool:
        """Whether one of the roles may take the action on the resource."""
        return any(self._decide(r, resource, action) for r in self.known(roles))

    def grants(self, roles: Iterable[str]) -> list[tuple[str, str]]:
        """Every (resource, action) the roles hold, as the file writes them."""
        return sorted({g for role in self.known(roles) for g in self._grants[role]})

    def _enforce(self, role: str, resource: str, action: str) -> bool:
        with self._lock:
            return self._enforcer.enforce(role, resource, action) is True
