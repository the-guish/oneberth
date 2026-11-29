# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The package against a real Keycloak, in Docker, with the realm of
``keycloak_realm.json``.

A person signs in at Keycloak's own page, the session is checked with
Keycloak's token endpoint, and a sign-out reaches its revocation endpoint. A
group of Keycloak gives a role, and the role a permission. The tests are marked
``docker``, and skip without a daemon.
"""

from __future__ import annotations

import html
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

import httpx2
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from oneberth_access import (
    Access,
    Config,
    IdentityProvider,
    Principal,
    read_roles,
    require,
    signed_in,
)

pytestmark = pytest.mark.docker

IMAGE = "quay.io/keycloak/keycloak:26.8.2"
REALM = Path(__file__).parent / "keycloak_realm.json"
PUBLIC_URL = "http://localhost:8000"
SESSION = "oneberth_access_8000"
ORIGIN = {"Origin": PUBLIC_URL}
START_SECONDS = 180
ROLES = read_roles(
    {
        "roles": {
            "editor": {
                "permissions": ["orders:read", "orders:write"],
                "groups": ["orders-editors"],
            },
            "viewer": {"permissions": ["orders:read"], "groups": ["orders-viewers"]},
        }
    }
)


def docker_running() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        subprocess.run(["docker", "info"], capture_output=True, timeout=20, check=True)
    except (subprocess.SubprocessError, OSError):
        return False
    return True


@pytest.fixture(scope="module")
def issuer() -> Iterator[str]:
    """A Keycloak with the realm, and the issuer of that realm."""
    if not docker_running():
        pytest.skip("no Docker daemon: these tests start Keycloak")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    name = f"oneberth-access-keycloak-{port}"
    subprocess.run(
        ["docker", "run", "--detach", "--rm", "--name", name,
         "--publish", f"127.0.0.1:{port}:8080",
         "--volume", f"{REALM}:/opt/keycloak/data/import/realm.json:ro",
         IMAGE, "start-dev", "--import-realm"],
        check=True, capture_output=True, timeout=600,
    )  # fmt: skip
    url = f"http://localhost:{port}/realms/access"
    try:
        deadline = time.monotonic() + START_SECONDS
        while True:
            try:
                httpx2.get(f"{url}/.well-known/openid-configuration").raise_for_status()
                break
            except httpx2.HTTPError:
                if time.monotonic() > deadline:
                    logs = subprocess.run(
                        ["docker", "logs", "--tail", "30", name],
                        capture_output=True, text=True, timeout=30,
                    )  # fmt: skip
                    raise AssertionError(
                        f"Keycloak did not start: {logs.stdout}"
                    ) from None
                time.sleep(1)
        yield url
    finally:
        subprocess.run(
            ["docker", "rm", "--force", name], capture_output=True, timeout=60
        )


class Site:
    """An application on the real Keycloak, and a browser."""

    def __init__(self, issuer: str) -> None:
        self.issuer = issuer
        self.ahead = 0.0
        identity_provider = IdentityProvider(
            issuer=issuer,
            client_id="orders",
            client_secret="orders-secret",
            groups_claim="groups",
        )
        access = Access(
            Config(
                public_url=PUBLIC_URL,
                identity_provider=identity_provider,
                session_secret="s" * 32,
                roles=ROLES,
            ),
            clock=lambda: time.time() + self.ahead,
        )
        self.app = FastAPI()
        access.install(self.app)

        @self.app.get("/orders", dependencies=[Depends(signed_in)])
        async def orders() -> list[str]:
            return ["first"]

        @self.app.post("/orders")
        async def add(who: Annotated[Principal, Depends(signed_in)]) -> Any:
            return {"by": who.name}

        @self.app.get("/me")
        async def me(who: Annotated[Principal, Depends(signed_in)]) -> Any:
            return {"name": who.name, "roles": sorted(who.roles)}

        @self.app.get("/drafts")
        async def drafts(
            who: Annotated[Principal, Depends(require("orders:write"))],
        ) -> Any:
            return {"by": who.name}

        self.browser = TestClient(self.app, base_url=PUBLIC_URL)

    def sign_in(self, username: str, password: str) -> httpx2.Response:
        """The person signs in at Keycloak's page, as a browser would."""
        login = self.browser.get("/auth/login", follow_redirects=False)
        assert login.status_code == 302, login.text
        with httpx2.Client() as at_keycloak:
            page = at_keycloak.get(login.headers["location"])
            form = re.search(r'<form[^>]*action="([^"]+)"', page.text)
            assert form is not None, page.text[:400]
            # Keycloak's cookies are Secure. A browser sends those to localhost
            # over http, and an HTTP client does not: they are sent by hand.
            cookies = [c.split(";", 1)[0] for c in page.headers.get_list("set-cookie")]
            done = at_keycloak.post(
                html.unescape(form.group(1)),
                data={"username": username, "password": password},
                headers={"Cookie": "; ".join(cookies)},
            )
        assert done.status_code == 302, done.text[:400]
        return self.browser.get(done.headers["location"], follow_redirects=False)


@pytest.fixture
def site(issuer: str) -> Site:
    return Site(issuer)


def test_a_person_signs_in_at_keycloaks_page(site: Site) -> None:
    callback = site.sign_in("alice", "alice-password")

    assert callback.status_code == 303
    principal = site.browser.get("/auth/session").json()["principal"]
    assert principal["name"] == "Alice Example"
    assert principal["email"] == "alice@example.com"
    assert principal["issuer"] == site.issuer
    assert site.browser.post("/orders", headers=ORIGIN).json() == {
        "by": "Alice Example"
    }


def test_the_groups_of_keycloak_give_the_roles(site: Site) -> None:
    site.sign_in("bob", "bob-password")

    assert site.browser.get("/me").json() == {
        "name": "Bob Example",
        "roles": ["viewer"],
    }


def test_a_person_of_the_group_holds_the_permission(site: Site) -> None:
    site.sign_in("alice", "alice-password")

    assert site.browser.get("/drafts").json() == {"by": "Alice Example"}


def test_a_person_of_another_group_is_refused_the_permission(site: Site) -> None:
    site.sign_in("bob", "bob-password")

    answer = site.browser.get("/drafts")

    assert answer.status_code == 403
    assert answer.json()["error"] == "Forbidden"


def test_a_wrong_password_is_no_sign_in(site: Site) -> None:
    with pytest.raises(AssertionError):
        site.sign_in("alice", "not-her-password")

    assert site.browser.get("/orders").status_code == 401


def test_an_aged_session_is_checked_with_keycloak(site: Site) -> None:
    site.sign_in("alice", "alice-password")
    before = site.browser.cookies[SESSION]

    site.ahead += 6 * 60
    answer = site.browser.get("/me")

    assert answer.json()["roles"] == ["editor"]
    assert SESSION in answer.headers["set-cookie"]
    assert site.browser.cookies[SESSION] != before


def test_a_sign_out_reaches_keycloak_and_ends_a_copy_of_the_cookie(site: Site) -> None:
    site.sign_in("alice", "alice-password")
    copied = site.browser.cookies[SESSION]

    assert site.browser.post("/auth/logout", headers=ORIGIN).status_code == 204

    thief = TestClient(site.app, base_url=PUBLIC_URL, cookies={SESSION: copied})
    assert thief.get("/orders").status_code == 200  # until its next check
    site.ahead += 6 * 60
    assert thief.get("/orders").status_code == 401
