# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The shell's configuration: the addresses of the applications."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from oneberth_access._config import _checked_url, _no_unknown
from oneberth_access._errors import ConfigError

_SHELL_KEYS = {"applications"}


@dataclass(frozen=True, slots=True)
class ShellConfig:
    """The applications of the rail: their origins, in the rail's order."""

    applications: tuple[str, ...]

    def __post_init__(self) -> None:
        if isinstance(self.applications, str) or not self.applications:
            raise ConfigError("the shell: applications is a list of addresses")
        found: list[str] = []
        for address in self.applications:
            if not isinstance(address, str):
                raise ConfigError(f"the shell: the address {address!r} is no string")
            _checked_url(address, "the shell: the address", path=False)
            origin = address.rstrip("/").lower()
            if origin in found:
                raise ConfigError(f"the shell: the address {origin} comes twice")
            found.append(origin)
        object.__setattr__(self, "applications", tuple(found))


def read_shell_config(table: Mapping[str, Any]) -> ShellConfig:
    """A ``ShellConfig`` from a TOML table."""
    _no_unknown("the shell", table, _SHELL_KEYS)
    applications = table.get("applications")
    if not isinstance(applications, list):
        raise ConfigError("the shell: applications is a list of addresses")
    return ShellConfig(tuple(applications))


def load_shell_config(path: str | os.PathLike[str]) -> ShellConfig:
    """A ``ShellConfig`` from a TOML file."""
    file = Path(path)
    try:
        with file.open("rb") as handle:
            table = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{file}: {error}") from None
    return read_shell_config(table)
