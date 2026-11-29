# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The calls between two applications: the called side, which takes the proof
and names the principal, and the calling side, ``Access.calling``. Both run in
memory, through the stand-in identity provider and ``transport_to``."""

from __future__ import annotations

import logging
from typing import Annotated, Any

import httpx2
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from oneberth_access import (
    Access,
    Call,
    ConfigError,
    Principal,
    read_roles,
    require,
    signed_in,
)
from oneberth_access.testing import StandInIdentityProvider, sign_in, transport_to

CALLED = "https://todo.example.com"
CALLER = "https://notes.example.com"
NOTES_SECRET = "notes-app secret of the tests, 0001"
MAIL_SECRET = "mail-app secret of the tests, 00001"
ROLES = read_roles(
    {
        "default_role": "user",
        "roles": {
            "user": {"permissions": ["own:read", "own:add", "own:write"]},
            "notes-application": {
                "permissions": ["own:add"],
                "applications": ["notes-app"],
            },
            "reminders": {
                "permissions": ["all:remind"],
                "applications": ["notes-app"],
            },
        },
    }
)
GRACE = "6f1c-grace"


def describe(who: Principal) -> dict[str, Any]:
    return {
        "subject": who.subject,
        "issuer": who.issuer,
        "name": who.name,
        "email": who.email,
        "roles": sorted(who.roles),
        "permissions": sorted(who.permissions),
        "application": who.application,
    }


def called_app(access: Access) -> FastAPI:
    app = FastAPI()
    access.install(app)

    @app.get("/me")
    async def me(who: Annotated[Principal, Depends(signed_in)]) -> Any:
        return describe(who)

    @app.post("/items")
    async def add(who: Annotated[Principal, Depends(require("own:add"))]) -> Any:
        return describe(who)

    @app.delete("/items")
    async def delete(who: Annotated[Principal, Depends(require("own:write"))]) -> Any:
        return describe(who)

    @app.get("/open")
    async def unguarded() -> str:
        return "open"

    return app


class Called:
    """The called application, which knows two callers."""

    def __init__(self) -> None:
        self.idp = StandInIdentityProvider()
        self.access = Access(
            self.idp.config(
                CALLED,
                roles=ROLES,
                callers={"notes-app": NOTES_SECRET, "mail-app": MAIL_SECRET},
            ),
            transport=self.idp.transport,
        )
        self.app = called_app(self.access)
        self.client = TestClient(self.app, base_url=CALLED)


@pytest.fixture
def called() -> Called:
    return Called()


def by(secret: str, user: str | None = None) -> dict[str, str]:
    """The headers of a call."""
    headers = {"Authorization": f"Bearer {secret}"}
    return headers if user is None else headers | {"Oneberth-User": user}


# The called side.


def test_a_call_for_a_user_acts_as_that_user_with_the_callers_roles(
    called: Called,
) -> None:
    answer = called.client.post("/items", headers=by(NOTES_SECRET, GRACE))

    assert answer.status_code == 200
    assert answer.json() == {
        "subject": GRACE,
        "issuer": called.idp.issuer,
        "name": GRACE,
        "email": None,
        "roles": ["notes-application", "reminders"],
        "permissions": ["all:remind", "own:add"],
        "application": "notes-app",
    }


def test_a_call_is_refused_what_its_roles_do_not_hold(called: Called) -> None:
    answer = called.client.delete("/items", headers=by(NOTES_SECRET, GRACE))

    assert answer.status_code == 403
    assert answer.json() == {
        "error": "Forbidden",
        "detail": "this needs the permission own:write",
    }


def test_a_batch_call_acts_as_the_system_user_of_the_caller(called: Called) -> None:
    answer = called.client.post("/items", headers=by(NOTES_SECRET))

    assert answer.status_code == 200
    who = answer.json()
    assert (who["subject"], who["name"]) == ("notes-app", "notes-app")
    assert who["application"] == "notes-app"


def test_a_call_never_holds_the_default_role(called: Called) -> None:
    answer = called.client.get("/me", headers=by(MAIL_SECRET, GRACE))

    assert answer.json()["roles"] == []
    assert answer.json()["application"] == "mail-app"
    assert called.client.post("/items", headers=by(MAIL_SECRET)).status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer another secret of at least 32 chars"},
        {"Authorization": f"Bearer {NOTES_SECRET}x"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer"},
        {"Authorization": f"Bearer {NOTES_SECRET}", "Oneberth-User": ""},
    ],
)
def test_a_call_that_proves_no_caller_is_answered_401(
    called: Called, headers: dict[str, str]
) -> None:
    for method, path in [("GET", "/me"), ("POST", "/items"), ("GET", "/open")]:
        answer = called.client.request(method, path, headers=headers)
        assert answer.status_code == 401, (method, path)
        assert answer.json() == {
            "error": "Unauthenticated",
            "detail": "the call proves no calling application",
        }


@pytest.mark.parametrize("authorization", [NOTES_SECRET, f"Basic {NOTES_SECRET}", ""])
def test_an_authorization_header_of_another_scheme_is_no_call(
    called: Called, authorization: str
) -> None:
    # A proxy in front of the application may add such a header to a browser's
    # requests. The session then serves as ever.
    sign_in(called.client, called.idp, sub="ada", name="Ada")
    headers = {"Authorization": authorization}

    assert called.client.get("/open", headers=headers).status_code == 200
    who = called.client.get("/me", headers=headers).json()
    assert (who["subject"], who["application"]) == ("ada", None)


def test_a_call_without_callers_configured_is_answered_401() -> None:
    idp = StandInIdentityProvider()
    access = Access(idp.config(CALLED, roles=ROLES), transport=idp.transport)
    client = TestClient(called_app(access), base_url=CALLED)

    assert client.get("/me", headers=by(NOTES_SECRET)).status_code == 401


def test_the_session_cookie_is_not_read_beside_an_authorization_header(
    called: Called,
) -> None:
    sign_in(called.client, called.idp, sub="ada", name="Ada")
    assert called.client.get("/me").json()["subject"] == "ada"

    as_caller = called.client.get("/me", headers=by(NOTES_SECRET, GRACE))
    unproven = called.client.get("/me", headers={"Authorization": "Bearer wrong"})

    assert as_caller.json()["subject"] == GRACE
    assert as_caller.json()["application"] == "notes-app"
    assert unproven.status_code == 401


def test_a_write_by_a_call_needs_no_origin(called: Called) -> None:
    sign_in(called.client, called.idp, sub="ada")

    answer = called.client.post("/items", headers=by(NOTES_SECRET, GRACE))
    elsewhere = called.client.post(
        "/items", headers=by(NOTES_SECRET) | {"Origin": "https://evil.example"}
    )

    assert answer.status_code == 200
    assert elsewhere.status_code == 200
    assert called.client.post("/items").json()["error"] == "CrossOrigin"


def test_each_accepted_call_logs_its_caller_its_user_and_its_request(
    called: Called, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="oneberth_access")

    called.client.post("/items", headers=by(NOTES_SECRET, GRACE))
    called.client.get("/open", headers=by(MAIL_SECRET))
    called.client.get("/me", headers={"Authorization": "Bearer wrong"})

    assert [r.getMessage() for r in caplog.records if r.levelname == "INFO"] == [
        f"call of notes-app as {GRACE}: POST /items",
        "call of mail-app as mail-app: GET /open",
    ]


def test_a_call_asks_the_identity_provider_nothing(called: Called) -> None:
    called.client.post("/items", headers=by(NOTES_SECRET, GRACE))

    assert called.idp.requests == []


# The calling side.


class Recorded:
    """A transport that answers 200 and keeps each request."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.transport = httpx2.MockTransport(self.handle)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(200, json={})


def caller_access(transport: httpx2.AsyncBaseTransport) -> Access:
    idp = StandInIdentityProvider()
    return Access(
        idp.config(CALLER, calls={"todo": Call(url=CALLED, secret=NOTES_SECRET)}),
        transport=transport,
    )


async def test_calling_sends_the_proof_and_the_user() -> None:
    recorded = Recorded()
    access = caller_access(recorded.transport)
    grace = Principal.of({"sub": GRACE, "name": "Grace Hopper"})

    async with access.calling("todo", user=grace) as todo:
        await todo.post("/api/items", json={"description": "a"})
    async with access.calling("todo", user="alan") as todo:
        await todo.get("/api/items")
    async with access.calling("todo") as todo:
        await todo.post("/api/reminders")

    first, second, batch = recorded.requests
    assert str(first.url) == f"{CALLED}/api/items"
    assert first.headers["authorization"] == f"Bearer {NOTES_SECRET}"
    assert first.headers["oneberth-user"] == GRACE
    assert second.headers["oneberth-user"] == "alan"
    assert batch.headers["authorization"] == f"Bearer {NOTES_SECRET}"
    assert "oneberth-user" not in batch.headers


async def test_calling_an_unknown_application_is_an_error() -> None:
    access = caller_access(Recorded().transport)

    with pytest.raises(ConfigError, match=r"no call 'mail': \[calls\.mail\]"):
        async with access.calling("mail"):
            pass


async def test_calling_needs_a_subject() -> None:
    access = caller_access(Recorded().transport)

    with pytest.raises(ValueError, match="non-empty subject"):
        async with access.calling("todo", user=""):
            pass


async def test_the_proof_goes_to_the_called_origin_alone() -> None:
    recorded = Recorded()
    access = caller_access(recorded.transport)

    async with access.calling("todo") as todo:
        with pytest.raises(ValueError, match=r"sends no request to evil\.example"):
            await todo.get("https://evil.example/steal")

    assert recorded.requests == []


# Two applications in memory.


def test_two_applications_in_memory_call_for_the_signed_in_user() -> None:
    called = Called()
    idp = called.idp
    caller = Access(
        idp.config(CALLER, calls={"todo": Call(url=CALLED, secret=NOTES_SECRET)}),
        transport=transport_to(
            {idp.issuer: idp.transport, CALLED: httpx2.ASGITransport(called.app)}
        ),
    )
    app = FastAPI()
    caller.install(app)

    @app.post("/to-do")
    async def to_do(who: Annotated[Principal, Depends(signed_in)]) -> Any:
        async with caller.calling("todo", user=who) as todo:
            answer = await todo.post("/items")
        return {"status": answer.status_code, "who": answer.json()}

    browser = TestClient(app, base_url=CALLER, headers={"Origin": CALLER})
    sign_in(browser, idp, sub=GRACE, name="Grace Hopper")

    answer = browser.post("/to-do").json()

    assert answer["status"] == 200
    assert answer["who"]["subject"] == GRACE
    assert answer["who"]["application"] == "notes-app"


async def test_transport_to_sends_each_origin_to_its_place() -> None:
    one, two = Recorded(), Recorded()
    transport = transport_to(
        {
            "https://one.example/realms/x": one.transport,
            "http://localhost:80": two.transport,
        }
    )

    async with httpx2.AsyncClient(transport=transport) as client:
        await client.get("https://ONE.example:443/a")
        await client.get("http://localhost/b")
        with pytest.raises(httpx2.ConnectError, match=r"no place for three\.example"):
            await client.get("https://three.example/")

    assert [r.url.path for r in one.requests] == ["/a"]
    assert [r.url.path for r in two.requests] == ["/b"]
