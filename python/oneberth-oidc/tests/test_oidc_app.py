# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""An application on oneberth-oidc, signed in through the stand-in provider.

The browser's sign-in, the bearers of services and devices, the dependency's
decisions and the checks on a request, through FastAPI's test client. Nothing
leaves the process: the stand-in answers over an ``httpx`` transport.
"""

from __future__ import annotations

import time
from typing import Annotated, Any

import httpx
import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from oneberth_oidc import Auth, Component, Principal, RoleMap, require
from oneberth_oidc.testing import StandInProvider

PUBLIC_URL = "https://app.example.com"
COOKIE = "__Host-oneberth_session"
ROLES = {
    "neorc/user": frozenset({"neorc/runs:read", "neorc/runs:start"}),
    "neorc/worker": frozenset({"neorc/tasks:claim"}),
}
OKTA: dict[str, Any] = {
    "issuer": "https://example.okta.com/oauth2/aus1",
    "roles_claim": ("groups",),
}
KEYCLOAK: dict[str, Any] = {
    "issuer": "https://keycloak.example.com/realms/apps",
    "roles_claim": ("realm_access.roles", "resource_access.{client_id}.roles"),
}


def neorc() -> Component:
    from fastapi import APIRouter

    router = APIRouter(prefix="/neorc")

    def who(principal: Principal) -> dict[str, Any]:
        return {
            "name": principal.name,
            "kind": principal.kind,
            "on": principal.resource,
        }

    @router.get("/runs")
    async def runs(p: Annotated[Principal, Depends(require("neorc/runs:read"))]) -> Any:
        return who(p)

    @router.post("/runs")
    async def start(
        p: Annotated[Principal, Depends(require("neorc/runs:start"))],
    ) -> Any:
        return who(p)

    @router.get("/queues/{queue}/tasks")
    async def tasks(
        queue: str,
        p: Annotated[Principal, Depends(require("neorc/tasks:claim", "queue"))],
    ) -> Any:
        return who(p)

    @router.get("/tasks")
    async def every_task(
        p: Annotated[Principal, Depends(require("neorc/tasks:claim"))],
    ) -> Any:
        return who(p)

    @router.post("/claim")
    async def claim(
        p: Annotated[Principal, Depends(require("neorc/tasks:claim", bound=True))],
    ) -> Any:
        return who(p)

    return Component(name="neorc", router=router, roles=ROLES)


class World:
    def __init__(self, **provider: Any) -> None:
        self.now = time.time()
        self.idp = StandInProvider(**provider)
        component = neorc()
        self.auth = Auth(
            self.idp.config(PUBLIC_URL),
            RoleMap.merge(component.roles),
            transport=self.idp.transport,
            clock=lambda: self.now,
        )
        app = FastAPI()
        self.auth.install(app)
        app.include_router(component.router)
        self.client = TestClient(app, base_url=PUBLIC_URL)

    def sign_in(self, return_to: str | None = None, **claims: Any) -> httpx.Response:
        params = {} if return_to is None else {"return_to": return_to}
        login = self.client.get(
            "/auth/login/idp", params=params, follow_redirects=False
        )
        assert login.status_code == 302
        callback = self.idp.authorize(login.headers["location"], **claims)
        done: httpx.Response = self.client.get(callback, follow_redirects=False)
        return done

    def bearer(self, token: str, path: str = "/neorc/runs") -> httpx.Response:
        answer: httpx.Response = self.client.get(
            path, headers={"authorization": f"Bearer {token}"}
        )
        return answer


@pytest.fixture
def world() -> World:
    return World(**OKTA)


@pytest.mark.parametrize(
    ("provider", "claims"),
    [
        (OKTA, {"groups": ["neorc/user", "Everyone"]}),
        (KEYCLOAK, {"realm_access": {"roles": ["neorc/user", "offline_access"]}}),
        (KEYCLOAK, {"resource_access": {"app": {"roles": ["neorc/user"]}}}),
    ],
    ids=["okta-groups", "keycloak-realm", "keycloak-client"],
)
def test_a_person_signs_in_in_the_browser(
    provider: dict[str, Any], claims: dict[str, Any]
) -> None:
    world = World(**provider)
    assert world.client.get("/neorc/runs").status_code == 401

    done = world.sign_in(
        "/ui/#/runs", name="Ada", email="ada@example.com", email_verified=True, **claims
    )

    assert done.status_code == 303
    assert done.headers["location"] == "/ui/#/runs"
    cookie = done.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    assert "httponly" in cookie.lower() and "secure" in cookie.lower()
    assert "samesite=lax" in cookie.lower()
    assert world.client.get("/neorc/runs").json() == {
        "name": "Ada",
        "kind": "person",
        "on": None,
    }
    session = world.client.get("/auth/session").json()
    assert session["principal"]["email"] == "ada@example.com"
    assert "neorc/user" in session["principal"]["roles"]
    assert session["providers"] == [
        {"id": "idp", "title": "Stand-in", "login": "/auth/login/idp"}
    ]


def test_an_unverified_email_is_left_out(world: World) -> None:
    world.sign_in(email="ada@example.com", email_verified=False, groups=["neorc/user"])

    assert world.client.get("/auth/session").json()["principal"]["email"] is None


def test_a_person_without_the_role_is_refused(world: World) -> None:
    world.sign_in(groups=["Everyone"])

    assert world.client.get("/neorc/runs").status_code == 403


def test_a_sign_out_ends_the_session(world: World) -> None:
    world.sign_in(groups=["neorc/user"])
    origin = {"origin": PUBLIC_URL, "content-type": "application/json"}

    assert world.client.post("/auth/logout", headers=origin).status_code == 204

    assert world.client.get("/auth/session").json()["principal"] is None
    assert world.client.get("/neorc/runs").status_code == 401


def test_a_session_ends_after_its_hours(world: World) -> None:
    world.sign_in(groups=["neorc/user"])
    world.now += 12 * 3600 - 1
    assert world.client.get("/neorc/runs").status_code == 200

    # The cookie is signed again on each answer: its end is kept inside it.
    world.now += 1

    assert world.client.get("/neorc/runs").status_code == 401


@pytest.mark.parametrize(
    "return_to",
    [
        "https://evil.example.com/",
        "//evil.example.com/",
        "/\\evil.example.com",
        "javascript:alert(1)",
        "/a b",
        "",
    ],
)
def test_a_sign_in_returns_to_this_origin_alone(world: World, return_to: str) -> None:
    done = world.sign_in(return_to, groups=["neorc/user"])

    assert done.headers["location"] == "/"


def test_a_callback_with_a_state_nobody_sent_is_refused(world: World) -> None:
    login = world.client.get("/auth/login/idp", follow_redirects=False)
    callback = world.idp.authorize(login.headers["location"], groups=["neorc/user"])
    forged = callback.replace("state=", "state=x")

    assert world.client.get(forged, follow_redirects=False).status_code == 400
    assert world.client.get("/auth/session").json()["principal"] is None


def test_an_id_token_signed_by_another_key_is_refused(world: World) -> None:
    login = world.client.get("/auth/login/idp", follow_redirects=False)
    callback = world.idp.authorize(login.headers["location"], groups=["neorc/user"])
    impostor = StandInProvider(**OKTA)

    def forged(claims: Any, **headers: Any) -> str:
        return impostor.sign(claims, kid=world.idp.kid)

    world.idp.sign = forged  # type: ignore[method-assign]

    assert world.client.get(callback, follow_redirects=False).status_code == 400


def test_an_unknown_provider_is_not_found(world: World) -> None:
    assert world.client.get("/auth/login/google").status_code == 404


def test_a_service_signs_in_with_client_credentials(world: World) -> None:
    world.idp.add_service("worker-a", "s3cret", groups=["neorc/worker:queue-a"])
    with httpx.Client(transport=world.idp.transport) as provider:
        answer = provider.post(
            f"{world.idp.issuer}/token",
            data={"grant_type": "client_credentials"},
            auth=("worker-a", "s3cret"),
        )
    token = answer.json()["access_token"]

    claimed = world.client.post(
        "/neorc/claim",
        headers={
            "authorization": f"Bearer {token}",
            "content-type": "application/json",
        },
    )

    assert claimed.json() == {"name": "worker-a", "kind": "service", "on": "queue-a"}


def test_a_bound_grant_holds_on_its_own_resource_alone(world: World) -> None:
    token = world.idp.access_token("w", cid="w", groups=["neorc/worker:queue-a"])

    assert world.bearer(token, "/neorc/queues/queue-a/tasks").status_code == 200
    assert world.bearer(token, "/neorc/queues/queue-b/tasks").status_code == 403
    # A route that names no resource serves every one, and refuses it.
    assert world.bearer(token, "/neorc/tasks").status_code == 403


def test_a_grant_for_every_resource_holds_on_any(world: World) -> None:
    token = world.idp.access_token("w", cid="w", groups=["neorc/worker"])

    assert world.bearer(token, "/neorc/queues/queue-b/tasks").json()["on"] == "queue-b"
    assert world.bearer(token, "/neorc/tasks").json()["on"] is None


def test_a_bearer_of_a_person_has_their_roles(world: World) -> None:
    token = world.idp.access_token("00u1", cid="cli", name="Ada", groups=["neorc/user"])

    assert world.bearer(token).json() == {"name": "Ada", "kind": "person", "on": None}


def _claims(idp: StandInProvider, **changes: Any) -> dict[str, Any]:
    now = int(time.time())
    claims = {
        "iss": idp.issuer,
        "sub": "w",
        "aud": idp.provider.audience,
        "iat": now,
        "exp": now + 300,
        "groups": ["neorc/user"],
    }
    claims.update(changes)
    return claims


def _unsigned(claims: dict[str, Any]) -> str:
    return jwt.encode(claims, key="", algorithm="none")


def _tampered(token: str) -> str:
    header, _, signature = token.split(".")
    other = jwt.encode({"sub": "admin"}, "k" * 32, "HS256").split(".")[1]
    return f"{header}.{other}.{signature}"


@pytest.mark.parametrize(
    "make",
    [
        lambda idp: _tampered(idp.sign(_claims(idp))),
        lambda idp: idp.sign(_claims(idp, exp=int(time.time()) - 120)),
        lambda idp: idp.sign(_claims(idp, nbf=int(time.time()) + 120)),
        lambda idp: idp.sign(_claims(idp, aud="account")),
        lambda idp: idp.sign(_claims(idp, iss="https://evil.example.com")),
        lambda idp: StandInProvider(**OKTA).sign(_claims(idp)),
        lambda idp: _unsigned(_claims(idp)),
        lambda idp: jwt.encode(_claims(idp), idp.provider.client_secret * 4, "HS256"),
        lambda idp: idp.sign({k: v for k, v in _claims(idp).items() if k != "exp"}),
        lambda idp: "not-a-jwt",
    ],
    ids=[
        "tampered",
        "expired",
        "not-yet-valid",
        "wrong-audience",
        "wrong-issuer",
        "another-key",
        "alg-none",
        "alg-hs256",
        "no-exp",
        "garbage",
    ],
)
def test_a_bearer_that_proves_nothing_is_refused(world: World, make: Any) -> None:
    assert world.bearer(world.idp.sign(_claims(world.idp))).status_code == 200

    refused = world.bearer(make(world.idp))

    assert refused.status_code == 401
    assert refused.headers["www-authenticate"] == "Bearer"
    # The session route answers who is asking, and never a 401.
    session = world.client.get(
        "/auth/session", headers={"authorization": f"Bearer {make(world.idp)}"}
    )
    assert session.status_code == 200
    assert session.json()["principal"] is None


def test_the_keys_are_fetched_once(world: World) -> None:
    for _ in range(3):
        assert world.bearer(
            world.idp.access_token("w", groups=["neorc/user"])
        ).is_success

    assert world.idp.requests.count("GET /oauth2/aus1/jwks") == 1
    assert (
        world.idp.requests.count("GET /oauth2/aus1/.well-known/openid-configuration")
        == 1
    )


def test_a_request_with_both_credentials_is_refused(world: World) -> None:
    world.sign_in(groups=["neorc/user"])
    token = world.idp.access_token("w", groups=["neorc/user"])

    refused = world.bearer(token)

    assert refused.status_code == 400
    assert refused.json()["error"] == "TwoCredentials"


def test_a_cookie_write_from_another_origin_is_refused(world: World) -> None:
    world.sign_in(groups=["neorc/user"])
    json = {"content-type": "application/json"}

    assert world.client.post("/neorc/runs", headers=json).status_code == 403
    evil = {**json, "origin": "https://evil.example.com"}
    assert world.client.post("/neorc/runs", headers=evil).json()["error"] == (
        "CrossOrigin"
    )
    ours = {**json, "origin": PUBLIC_URL}
    assert world.client.post("/neorc/runs", headers=ours).status_code == 200
    cross = {**ours, "sec-fetch-site": "cross-site"}
    assert world.client.post("/neorc/runs", headers=cross).status_code == 403
    form = {"origin": PUBLIC_URL, "content-type": "text/plain"}
    assert world.client.post("/neorc/runs", headers=form).status_code == 415


def test_a_bearer_write_skips_the_origin(world: World) -> None:
    token = world.idp.access_token("w", groups=["neorc/user"])
    headers = {"authorization": f"Bearer {token}", "content-type": "application/json"}

    assert world.client.post("/neorc/runs", headers=headers).status_code == 200
    headers["content-type"] = "application/x-www-form-urlencoded"
    assert world.client.post("/neorc/runs", headers=headers).status_code == 415
