# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The page helper ``/auth/oneberth.js``, and ``/auth/signed-in``: the page
where a sign-in in a new window ends. In memory, through the stand-in identity
provider."""

from __future__ import annotations

import re
from importlib.resources import files

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from oneberth_access import Access
from oneberth_access.testing import StandInIdentityProvider, sign_in

PUBLIC_URL = "https://orders.example.com"
PAGE_FILES = ("oneberth.js", "signed-in.html", "signed-in.js")


IDP = StandInIdentityProvider()


@pytest.fixture
def browser() -> TestClient:
    app = FastAPI()
    Access(IDP.config(PUBLIC_URL), transport=IDP.transport).install(app)
    return TestClient(app, base_url=PUBLIC_URL)


@pytest.mark.parametrize(
    ("path", "content_type"),
    [
        ("/auth/oneberth.js", "text/javascript; charset=utf-8"),
        ("/auth/signed-in", "text/html; charset=utf-8"),
        ("/auth/signed-in.js", "text/javascript; charset=utf-8"),
    ],
)
def test_the_page_routes_answer_with_their_content_types(
    browser: TestClient, path: str, content_type: str
) -> None:
    answer = browser.get(path)

    assert answer.status_code == 200
    assert answer.headers["content-type"] == content_type


def test_the_helper_exports_session_sign_in_and_sign_out(browser: TestClient) -> None:
    helper = browser.get("/auth/oneberth.js").text

    exported = re.findall(r"^export (?:async )?function (\w+)", helper, re.MULTILINE)
    assert exported == ["session", "signIn", "signOut"]


def test_a_sign_in_returns_to_the_query_and_the_hash_of_the_page(
    browser: TestClient,
) -> None:
    # The helper asks to return to the page's path, query and hash. A page may
    # keep its current screen in the hash.
    callback = sign_in(browser, IDP, return_to="/ui/?list=mine#/runs/42")

    assert callback.status_code == 303
    assert callback.headers["location"] == "/ui/?list=mine#/runs/42"


def test_a_sign_in_for_a_new_window_lands_on_the_signed_in_page(
    browser: TestClient,
) -> None:
    callback = sign_in(browser, IDP, return_to="/auth/signed-in")

    assert callback.status_code == 303
    assert callback.headers["location"] == "/auth/signed-in"
    landing = browser.get(callback.headers["location"])
    assert landing.status_code == 200
    assert browser.get("/auth/session").json()["principal"]["subject"] == "person-1"


def test_the_signed_in_page_loads_its_script_from_auth(browser: TestClient) -> None:
    landing = browser.get("/auth/signed-in").text

    scripts = re.findall(r"<script([^>]*)>(.*?)</script>", landing, re.DOTALL)
    assert scripts == [(' type="module" src="/auth/signed-in.js"', "")]
    assert "You are signed in. You may close this window." in landing


def test_the_page_files_ship_in_the_package() -> None:
    page = files("oneberth_access") / "page"

    for name in PAGE_FILES:
        assert "SPDX-License-Identifier: Apache-2.0" in (page / name).read_text()
