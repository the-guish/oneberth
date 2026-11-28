# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The package against a real Keycloak, in Docker, with the realm of
``keycloak_realm.json``.

A person signs in at Keycloak's own page, the session is checked with
Keycloak's token endpoint, a sign-out reaches its revocation endpoint, and a
service sends a token of the client credentials grant. The tests are marked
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

from oneberth_access import Access, Config, Principal, Provider, require, signed_in

pytestmark = pytest.mark.docker

IMAGE = "quay.io/keycloak/keycloak:26.8.2"
REALM = Path(__file__).parent / "keycloak_realm.json"
PUBLIC_URL = "http://localhost:8000"
SESSION = "oneberth_access_8000"
ORIGIN = {"Origin": PUBLIC_URL}
START_SECONDS = 180
POLICY = """\
p, viewer, orders, read
p, editor, orders, write
g, editor, viewer
g, orders-viewers, viewer
g, orders-editors, editor
g, orders-readers, viewer
"""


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

    def __init__(self, issuer: str, tmp_path: Path) -> None:
        self.issuer = issuer
        self.ahead = 0.0
        policy = tmp_path / "policy.csv"
        policy.write_text(POLICY)
        provider = Provider(
            id="keycloak",
            issuer=issuer,
            client_id="orders",
            client_secret="orders-secret",
            audience="orders-api",
            roles_claim=("groups", "realm_access.roles"),
        )
        access = Access(
            Config(
                public_url=PUBLIC_URL,
                policy=policy,
                providers=(provider,),
                session_secret="s" * 32,
            ),
            clock=lambda: time.time() + self.ahead,
        )
        self.app = FastAPI()
        access.install(self.app)

        @self.app.get("/orders", dependencies=[Depends(require("orders", "read"))])
        async def orders() -> list[str]:
            return ["first"]

        @self.app.post("/orders")
        async def add(
            who: Annotated[Principal, Depends(require("orders", "write"))],
        ) -> Any:
            return {"by": who.name}

        @self.app.get("/me")
        async def me(who: Annotated[Principal, Depends(signed_in)]) -> Any:
            return {"name": who.name, "kind": who.kind, "roles": sorted(who.roles)}

        self.browser = TestClient(self.app, base_url=PUBLIC_URL)

    def sign_in(self, username: str, password: str) -> httpx2.Response:
        """The person signs in at Keycloak's page, as a browser would."""
        login = self.browser.get("/auth/login/keycloak", follow_redirects=False)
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
def site(issuer: str, tmp_path: Path) -> Site:
    return Site(issuer, tmp_path)


def test_a_person_signs_in_at_keycloaks_page(site: Site) -> None:
    callback = site.sign_in("alice", "alice-password")

    assert callback.status_code == 303
    session = site.browser.get("/auth/session").json()
    assert session["principal"]["name"] == "Alice Example"
    assert session["principal"]["email"] == "alice@example.com"
    assert session["principal"]["issuer"] == site.issuer
    assert session["principal"]["roles"] == ["orders-editors"]
    assert site.browser.post("/orders", headers=ORIGIN).json() == {
        "by": "Alice Example"
    }


def test_a_role_of_keycloak_decides(site: Site) -> None:
    site.sign_in("bob", "bob-password")

    assert site.browser.get("/orders").status_code == 200
    assert site.browser.post("/orders", headers=ORIGIN).status_code == 403


def test_a_wrong_password_is_no_sign_in(site: Site) -> None:
    with pytest.raises(AssertionError):
        site.sign_in("alice", "not-her-password")

    assert site.browser.get("/orders").status_code == 401


def test_an_aged_session_is_checked_with_keycloak(site: Site) -> None:
    site.sign_in("alice", "alice-password")
    before = site.browser.cookies[SESSION]

    site.ahead += 6 * 60
    answer = site.browser.get("/me")

    assert answer.json()["roles"] == ["orders-editors"]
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


def test_a_service_sends_a_token_of_keycloak(site: Site) -> None:
    token = httpx2.post(
        f"{site.issuer}/protocol/openid-connect/token",
        data={"grant_type": "client_credentials"},
        auth=("billing", "billing-secret"),
    ).json()["access_token"]
    bearer = {"Authorization": f"Bearer {token}"}

    assert site.browser.get("/me", headers=bearer).json() == {
        "name": "service-account-billing",
        "kind": "service",
        "roles": ["orders-readers"],
    }
    assert site.browser.get("/orders", headers=bearer).status_code == 200
    assert site.browser.post("/orders", headers=bearer).status_code == 403


def test_a_token_changed_after_signing_is_refused(site: Site) -> None:
    token = httpx2.post(
        f"{site.issuer}/protocol/openid-connect/token",
        data={"grant_type": "client_credentials"},
        auth=("billing", "billing-secret"),
    ).json()["access_token"]
    head, body, signature = token.split(".")
    changed = {"Authorization": f"Bearer {head}.{body}.{signature[:-4]}AAAA"}

    answer = site.browser.get("/orders", headers=changed)

    assert answer.status_code == 401
    assert answer.json()["detail"] == "signature does not verify"


def test_a_token_for_another_audience_is_refused(site: Site) -> None:
    """The backend's own client gets tokens that do not name ``orders-api``."""
    token = httpx2.post(
        f"{site.issuer}/protocol/openid-connect/token",
        data={"grant_type": "client_credentials"},
        auth=("orders", "orders-secret"),
    ).json()

    answer = site.browser.get(
        "/orders", headers={"Authorization": f"Bearer {token.get('access_token')}"}
    )

    assert answer.status_code == 401
