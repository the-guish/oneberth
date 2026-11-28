# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""What an application hands to a host. The host composes it itself."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field

from fastapi import APIRouter

_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")


@dataclass(frozen=True, slots=True)
class Component:
    """An application's name, routes, roles, and what it starts and stops."""

    name: str
    router: APIRouter
    roles: Mapping[str, frozenset[str]] = field(default_factory=dict)
    """Each role's permissions. Both names start with ``<name>/``."""
    lifespan: Callable[[], AbstractAsyncContextManager[None]] | None = None

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"{self.name!r} is not an application name")
        prefix = f"{self.name}/"
        for role, permissions in self.roles.items():
            foreign = sorted(p for p in permissions if not p.startswith(prefix))
            if not role.startswith(prefix) or foreign:
                raise ValueError(
                    f"role {role!r} and its permissions must start with {prefix!r}"
                )
