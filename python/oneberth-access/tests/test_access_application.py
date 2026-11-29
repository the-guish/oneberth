# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""What an application says of itself to the shell, and who may show it in a
frame. In memory, through the stand-in identity provider."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import Response

from oneberth_access import Access, Application, ConfigError
from oneberth_access.testing import StandInIdentityProvider

PUBLIC_URL = "https://orders.example.com"
SHELL = "https://shell.example.com"
ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"/>'

IDP = StandInIdentityProvider()


def browser(**settings: Any) -> TestClient:
    """A browser of an application with these settings, and a page of its own
    that sets its own Content-Security-Policy."""
    app = FastAPI()
    Access(IDP.config(PUBLIC_URL, **settings), transport=IDP.transport).install(app)

    @app.get("/")
    async def page() -> Response:
        return Response(
            "<p>orders</p>",
            media_type="text/html",
            headers={"Content-Security-Policy": "default-src 'self'"},
        )

    return TestClient(app, base_url=PUBLIC_URL)


@pytest.fixture
def icon(tmp_path: Path) -> Path:
    file = tmp_path / "icon.svg"
    file.write_text(ICON)
    return file


def test_the_application_says_its_title_and_its_icon(icon: Path) -> None:
    answer = browser(
        shell=SHELL, application=Application(title="Orders", icon=icon)
    ).get("/auth/application", headers={"Origin": SHELL})

    assert answer.status_code == 200
    assert answer.json() == {"title": "Orders", "icon": f"{PUBLIC_URL}/auth/icon"}
    assert answer.headers["access-control-allow-origin"] == SHELL
    assert "access-control-allow-credentials" not in answer.headers


def test_an_application_says_null_for_what_it_does_not_configure() -> None:
    answer = browser().get("/auth/application")

    assert answer.json() == {"title": None, "icon": None}
    assert "access-control-allow-origin" not in answer.headers


def test_the_icon_is_served_with_its_content_type(icon: Path) -> None:
    answer = browser(application=Application(icon=icon)).get("/auth/icon")

    assert answer.status_code == 200
    assert answer.headers["content-type"] == "image/svg+xml"
    assert answer.text == ICON


def test_an_application_without_an_icon_answers_404() -> None:
    answer = browser(application=Application(title="Orders")).get("/auth/icon")

    assert answer.status_code == 404
    assert answer.json()["error"] == "NotFound"


@pytest.mark.parametrize("path", ["/", "/auth/session", "/auth/missing"])
def test_the_shell_alone_may_frame_every_answer(path: str) -> None:
    answer = browser(shell=SHELL).get(path)

    assert f"frame-ancestors {SHELL}" in answer.headers.get_list(
        "content-security-policy"
    )


@pytest.mark.parametrize("path", ["/", "/auth/session", "/auth/missing"])
def test_without_a_shell_nobody_may_frame_an_answer(path: str) -> None:
    answer = browser().get(path)

    assert "frame-ancestors 'none'" in answer.headers.get_list(
        "content-security-policy"
    )


def test_the_application_keeps_its_own_policy_beside_the_framing() -> None:
    answer = browser(shell=SHELL).get("/")

    assert answer.headers.get_list("content-security-policy") == [
        "default-src 'self'",
        f"frame-ancestors {SHELL}",
    ]


def test_a_refusal_before_routing_carries_the_framing() -> None:
    client = browser()
    client.cookies.set("__Host-Http-oneberth_access", "anything")

    answer = client.post("/auth/logout", headers={"Origin": "https://evil.example"})

    assert answer.status_code == 403
    assert answer.headers.get_list("content-security-policy") == [
        "frame-ancestors 'none'"
    ]


@pytest.mark.parametrize(
    "shell",
    ["http://shell.example.com", "https://shell.example.com/rail", "shell.example.com"],
)
def test_the_shell_is_an_origin(shell: str) -> None:
    with pytest.raises(ConfigError, match="shell"):
        IDP.config(PUBLIC_URL, shell=shell)


def test_a_loopback_shell_may_speak_http() -> None:
    assert IDP.config(PUBLIC_URL, shell="http://localhost:8000/").shell == (
        "http://localhost:8000"
    )
