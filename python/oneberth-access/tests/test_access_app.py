# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""An application on oneberth-access, signed in through the stand-in provider.

The browser's sign-in, the session and its checks with the provider, bearers,
the decisions of the policy and the checks on a request, through FastAPI's
test client. Nothing leaves the process.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from oneberth_access import Access, Config, Principal, Provider, require, signed_in
from oneberth_access.testing import StandInProvider, sign_in

PUBLIC_URL = "https://orders.example.com"
SESSION = "__Host-Http-oneberth_access"
LOGIN = "__Host-Http-oneberth_access_login"
ORIGIN = {"Origin": PUBLIC_URL}
POLICY = """\
p, viewer, orders, read
p, editor, orders, write
g, editor, viewer
g, orders-viewers, viewer
g, orders-editors, editor
"""


class Site:
    """An application, its stand-in provider, and a browser."""

    def __init__(
        self, tmp_path: Path, idp: StandInProvider | None = None, **settings: Any
    ):
        self.idp = idp or StandInProvider()
        self.ahead = 0.0
        policy = tmp_path / "policy.csv"
        policy.write_text(POLICY)
        self.access = Access(
            self.idp.config(PUBLIC_URL, policy, **settings),
            transport=self.idp.transport,
            clock=lambda: time.time() + self.ahead,
        )
        self.app = application(self.access)
        self.browser = TestClient(self.app, base_url=PUBLIC_URL)

    def minutes_pass(self, minutes: float) -> None:
        self.ahead += minutes * 60

    def asked(self, path: str) -> int:
        return sum(request.endswith(path) for request in self.idp.requests)


def application(access: Access) -> FastAPI:
    app = FastAPI()
    access.install(app)

    @app.get("/orders", dependencies=[Depends(require("orders", "read"))])
    async def orders() -> list[str]:
        return ["first"]

    @app.post("/orders")
    async def add(
        who: Annotated[Principal, Depends(require("orders", "write"))],
    ) -> Any:
        return {"by": who.name, "kind": who.kind}

    @app.get("/me")
    async def me(who: Annotated[Principal, Depends(signed_in)]) -> Any:
        return {"subject": who.subject, "roles": sorted(who.roles), "email": who.email}

    @app.get("/open")
    async def unguarded() -> str:
        return "open"

    return app


@pytest.fixture
def site(tmp_path: Path) -> Site:
    return Site(tmp_path)


def cookies_set(response: httpx2.Response) -> dict[str, str]:
    return {c.split("=", 1)[0]: c for c in response.headers.get_list("set-cookie")}


# The sign-in.


def test_the_login_sends_the_browser_to_the_provider(site: Site) -> None:
    login = site.browser.get("/auth/login/idp", follow_redirects=False)

    assert login.status_code == 302
    url = urlsplit(login.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{site.idp.issuer}/authorize"
    assert query["response_type"] == "code"
    assert query["client_id"] == "app"
    assert query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == f"{PUBLIC_URL}/auth/callback/idp"
    assert {"state", "nonce", "code_challenge"} <= set(query)
    assert "client_secret" not in login.headers["location"]


def test_the_redirect_uri_comes_from_the_configuration_not_the_host(site: Site) -> None:
    login = site.browser.get(
        "/auth/login/idp", headers={"Host": "evil.example"}, follow_redirects=False
    )

    assert (
        f"redirect_uri={PUBLIC_URL.replace(':', '%3A').replace('/', '%2F')}"
        in (login.headers["location"])
    )


def test_a_sign_in_sets_a_sealed_cookie_and_returns_to_the_application(
    site: Site,
) -> None:
    callback = sign_in(
        site.browser, site.idp, groups=["orders-editors"], return_to="/app?tab=2"
    )

    assert callback.status_code == 303
    assert callback.headers["location"] == "/app?tab=2"
    session = cookies_set(callback)[SESSION]
    for attribute in ("Path=/", "HttpOnly", "SameSite=Strict", "Secure", "Max-Age=28"):
        assert attribute in session
    assert "Domain" not in session
    assert cookies_set(callback)[LOGIN].startswith(f"{LOGIN}=; ")
    assert site.browser.get("/orders").json() == ["first"]


def test_the_browser_holds_no_token_and_cannot_read_its_session(site: Site) -> None:
    callback = sign_in(site.browser, site.idp, groups=["orders-editors"], name="Ada")

    value = site.browser.cookies[SESSION]
    assert value.startswith("gAAAA")  # a Fernet token: encrypted, then signed
    for known in ("person-1", "Ada", "orders-editors", "eyJ"):
        assert known not in callback.headers["set-cookie"]
    assert "access_token" not in callback.text
    assert "token" not in site.browser.get("/auth/session").text


def test_the_pending_sign_in_is_a_lax_cookie_of_ten_minutes(site: Site) -> None:
    login = site.browser.get("/auth/login/idp", follow_redirects=False)

    cookie = cookies_set(login)[LOGIN]
    for attribute in ("Path=/", "HttpOnly", "SameSite=Lax", "Secure", "Max-Age=600"):
        assert attribute in cookie


@pytest.mark.parametrize(
    "return_to",
    ["https://evil.example/", "//evil.example", "/\\evil.example", "app", "/a b", ""],
)
def test_a_sign_in_returns_to_this_origin_alone(site: Site, return_to: str) -> None:
    callback = sign_in(site.browser, site.idp, return_to=return_to)

    assert callback.headers["location"] == "/"


def test_the_session_says_who_is_asking_and_what_they_may_do(site: Site) -> None:
    before = site.browser.get("/auth/session")
    sign_in(
        site.browser,
        site.idp,
        groups=["orders-editors", "Everyone"],
        name="Ada",
        email="ada@example.com",
        email_verified=True,
    )
    after = site.browser.get("/auth/session")

    assert before.status_code == 200
    assert before.json() == {
        "principal": None,
        "permissions": [],
        "providers": [{"id": "idp", "title": "Stand-in", "login": "/auth/login/idp"}],
        "local": False,
    }
    assert after.headers["cache-control"] == "no-store"
    assert after.json()["principal"] == {
        "subject": "person-1",
        "issuer": site.idp.issuer,
        "name": "Ada",
        "email": "ada@example.com",
        "kind": "person",
        "roles": ["orders-editors"],
    }
    assert after.json()["permissions"] == [
        {"resource": "orders", "action": "read"},
        {"resource": "orders", "action": "write"},
    ]


def test_an_unverified_email_is_not_an_email(site: Site) -> None:
    sign_in(site.browser, site.idp, email="ada@example.com")

    assert site.browser.get("/me").json()["email"] is None


def test_a_callback_without_the_browser_that_started_it_is_refused(site: Site) -> None:
    login = site.browser.get("/auth/login/idp", follow_redirects=False)
    callback = site.idp.authorize(login.headers["location"])
    another_browser = TestClient(site.app, base_url=PUBLIC_URL)

    answer = another_browser.get(callback, follow_redirects=False)

    assert answer.status_code == 400
    assert answer.json()["error"] == "SignInFailed"
    assert SESSION not in another_browser.cookies


def test_a_callback_is_used_once(site: Site) -> None:
    login = site.browser.get("/auth/login/idp", follow_redirects=False)
    callback = site.idp.authorize(login.headers["location"])
    assert site.browser.get(callback, follow_redirects=False).status_code == 303
    site.browser.cookies.delete(SESSION)

    assert site.browser.get(callback, follow_redirects=False).status_code == 400
    assert SESSION not in site.browser.cookies


def test_a_refusal_at_the_provider_is_no_sign_in(site: Site) -> None:
    site.browser.get("/auth/login/idp", follow_redirects=False)

    answer = site.browser.get("/auth/callback/idp?error=access_denied&state=x")

    assert answer.status_code == 400
    assert SESSION not in site.browser.cookies


@pytest.mark.parametrize(
    "wrong",
    [
        {"nonce": "another"},
        {"aud": "another-client"},
        {"iss": "https://evil.example"},
        {"exp": 1_000_000},
        {"sub": ""},
    ],
)
def test_an_id_token_that_fails_a_check_is_no_sign_in(
    site: Site, wrong: dict[str, Any]
) -> None:
    answer = sign_in(site.browser, site.idp, **wrong)

    assert answer.status_code == 400
    assert SESSION not in site.browser.cookies


def test_an_id_token_signed_by_another_key_is_no_sign_in(site: Site) -> None:
    impostor = StandInProvider()
    impostor.kid = site.idp.kid
    login = site.browser.get("/auth/login/idp", follow_redirects=False)
    callback = site.idp.authorize(login.headers["location"])
    site.idp.sign = impostor.sign  # type: ignore[method-assign]

    assert site.browser.get(callback, follow_redirects=False).status_code == 400
    assert SESSION not in site.browser.cookies


def test_a_provider_that_names_another_issuer_signs_nobody_in(tmp_path: Path) -> None:
    idp = StandInProvider()
    idp.metadata = lambda: {"issuer": "https://evil.example"}  # type: ignore[method-assign]
    site = Site(tmp_path, idp)

    assert site.browser.get("/auth/login/idp").status_code == 503


def test_a_provider_out_of_reach_signs_nobody_in(site: Site) -> None:
    site.idp.down = True

    answer = site.browser.get("/auth/login/idp")

    assert answer.status_code == 503
    assert answer.json()["error"] == "ProviderUnavailable"


def test_an_unknown_provider_is_not_found(site: Site) -> None:
    assert site.browser.get("/auth/login/nobody").status_code == 404
    assert site.browser.get("/auth/callback/nobody").status_code == 404


def test_a_cookie_sealed_with_another_secret_is_no_session(
    site: Site, tmp_path: Path
) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors"])
    other = Site(tmp_path, site.idp)

    other.browser.cookies.set(SESSION, site.browser.cookies[SESSION])

    assert other.browser.get("/orders").status_code == 401


def test_a_session_of_a_provider_no_longer_configured_is_no_session(
    site: Site, tmp_path: Path
) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors"])
    renamed = StandInProvider(id="renamed")
    config = site.access.config
    access = Access(
        Config(
            public_url=PUBLIC_URL,
            policy=config.policy,
            providers=(renamed.provider,),
            session_secret=config.session_secret,
        ),
        transport=renamed.transport,
    )
    later = TestClient(application(access), base_url=PUBLIC_URL)

    later.cookies.set(SESSION, site.browser.cookies[SESSION])

    assert later.get("/orders").status_code == 401
    assert later.post("/auth/logout", headers=ORIGIN).status_code == 204


def test_a_sign_in_cookie_is_no_session(site: Site) -> None:
    site.browser.get("/auth/login/idp", follow_redirects=False)

    site.browser.cookies.set(SESSION, site.browser.cookies[LOGIN])

    assert site.browser.get("/orders").status_code == 401


# What a caller may do.


def test_nobody_is_answered_401(site: Site) -> None:
    answer = site.browser.get("/orders")

    assert answer.status_code == 401
    assert answer.json() == {
        "error": "Unauthenticated",
        "detail": "sign in, or send a bearer",
    }
    assert answer.headers["www-authenticate"] == "Bearer"
    assert site.browser.get("/open").json() == "open"


def test_a_role_decides_what_a_person_may_do(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])

    assert site.browser.get("/orders").status_code == 200
    refused = site.browser.post("/orders", headers=ORIGIN)
    assert refused.status_code == 403
    assert refused.json() == {
        "error": "Forbidden",
        "detail": "no role allows write on orders",
    }
    assert refused.headers["www-authenticate"] == 'Bearer error="insufficient_scope"'


def test_a_person_without_a_role_of_the_policy_is_signed_in_and_may_do_nothing(
    site: Site,
) -> None:
    sign_in(site.browser, site.idp, groups=["Everyone"])

    assert site.browser.get("/me").json()["roles"] == []
    assert site.browser.get("/orders").status_code == 403


def test_require_needs_the_application_installed() -> None:
    app = FastAPI()

    @app.get("/orders", dependencies=[Depends(require("orders", "read"))])
    async def orders() -> None: ...

    with pytest.raises(RuntimeError, match=r"require needs Access\.install"):
        TestClient(app).get("/orders")


# The checks on a request.


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example"},
        {"Origin": "https://sub.orders.example.com"},
        {"Origin": "http://orders.example.com"},
        {"Origin": "null"},
        {"Origin": PUBLIC_URL, "Sec-Fetch-Site": "cross-site"},
        {"Origin": PUBLIC_URL, "Sec-Fetch-Site": "same-site"},
        {"Origin": PUBLIC_URL, "Sec-Fetch-Site": "none"},
    ],
)
def test_a_write_with_the_cookie_comes_from_the_applications_own_origin(
    site: Site, headers: dict[str, str]
) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors"])

    for method in ("POST", "PUT", "PATCH", "DELETE"):
        answer = site.browser.request(method, "/orders", headers=headers)
        assert answer.status_code == 403, method
        assert answer.json()["error"] == "CrossOrigin"


def test_a_write_from_the_applications_own_origin_passes(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors"], name="Ada")

    for headers in (ORIGIN, ORIGIN | {"Sec-Fetch-Site": "same-origin"}):
        assert site.browser.post("/orders", headers=headers).json() == {
            "by": "Ada",
            "kind": "person",
        }


def test_a_bearer_and_the_cookie_together_are_refused(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors"])
    bearer = {"Authorization": f"Bearer {site.idp.access_token('svc')}"}

    answer = site.browser.get("/orders", headers=bearer)

    assert answer.status_code == 400
    assert answer.json()["error"] == "TwoCredentials"


# The session, as it ages.


def test_a_fresh_session_asks_the_provider_nothing(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    site.idp.requests.clear()
    site.minutes_pass(4)

    for _ in range(5):
        assert site.browser.get("/orders").status_code == 200

    assert site.idp.requests == []


def test_an_aged_session_is_checked_with_the_provider_once(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    site.minutes_pass(6)

    first = site.browser.get("/orders")
    for _ in range(5):
        assert site.browser.get("/orders").status_code == 200

    assert first.status_code == 200
    assert "SameSite=Strict" in cookies_set(first)[SESSION]
    assert site.asked("/token") == 2  # the sign-in, and one check


def test_a_check_brings_the_roles_the_provider_gives_now(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    assert site.browser.post("/orders", headers=ORIGIN).status_code == 403

    site.idp.change("person-1", groups=["orders-editors"], name="Ada L.")
    site.minutes_pass(6)

    assert site.browser.post("/orders", headers=ORIGIN).json()["by"] == "Ada L."
    site.idp.change("person-1", groups=[])
    site.minutes_pass(6)
    assert site.browser.get("/orders").status_code == 403


def test_a_session_the_provider_ended_ends_here_at_the_next_check(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    site.idp.end_sessions("person-1")
    assert site.browser.get("/orders").status_code == 200

    site.minutes_pass(6)
    answer = site.browser.get("/orders")

    assert answer.status_code == 401
    assert cookies_set(answer)[SESSION].startswith(f"{SESSION}=; ")
    assert SESSION not in site.browser.cookies


def test_a_session_serves_while_the_provider_is_out_of_reach(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    site.idp.down = True
    site.minutes_pass(6)
    site.idp.requests.clear()

    for _ in range(5):
        assert site.browser.get("/orders").status_code == 200

    assert len(site.idp.requests) == 1  # then the provider is left alone a moment


def test_a_session_serves_while_the_provider_says_try_later(tmp_path: Path) -> None:
    idp = StandInProvider()
    site = Site(tmp_path, idp)
    sign_in(site.browser, idp, groups=["orders-viewers"])
    busy = httpx2.Response(400, json={"error": "temporarily_unavailable"})
    idp.transport.handler = lambda request: busy
    site.minutes_pass(6)

    assert site.browser.get("/orders").status_code == 200
    assert SESSION in site.browser.cookies


def test_a_session_ends_after_its_hours_whatever_the_provider_says(
    tmp_path: Path,
) -> None:
    site = Site(tmp_path, session_hours=1)
    sign_in(site.browser, site.idp, groups=["orders-viewers"])

    site.minutes_pass(59)
    assert site.browser.get("/orders").status_code == 200
    site.minutes_pass(2)

    assert site.browser.get("/orders").status_code == 401


def test_a_session_without_a_refresh_token_is_never_checked(site: Site) -> None:
    site.idp.refresh_tokens = False
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    site.idp.requests.clear()
    site.minutes_pass(60)

    assert site.browser.get("/orders").status_code == 200
    assert site.idp.requests == []


def test_a_refresh_that_names_another_person_ends_the_session(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    site.idp.change("person-1", sub="person-2")
    site.minutes_pass(6)

    assert site.browser.get("/orders").status_code == 401


def test_a_refresh_with_a_forged_id_token_ends_the_session(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    impostor = StandInProvider()
    impostor.kid = site.idp.kid
    site.idp.sign = impostor.sign  # type: ignore[method-assign]
    site.minutes_pass(6)

    assert site.browser.get("/orders").status_code == 401
    assert SESSION not in site.browser.cookies


def test_a_session_too_large_for_a_cookie_is_kept_without_its_refresh_token(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    site.idp.refresh_token_bytes = 4000

    callback = sign_in(site.browser, site.idp, groups=["orders-viewers"])

    assert len(cookies_set(callback)[SESSION]) < 4096
    assert "does not fit a cookie with its refresh token" in caplog.text
    site.idp.requests.clear()
    site.minutes_pass(6)
    assert site.browser.get("/orders").status_code == 200
    assert site.idp.requests == []


async def test_the_requests_of_one_page_cost_one_check(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    cookie = {"Cookie": f"{SESSION}={site.browser.cookies[SESSION]}"}
    site.minutes_pass(6)
    site.idp.requests.clear()

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=site.app), base_url=PUBLIC_URL
    ) as page:
        answers = await asyncio.gather(
            *(page.get("/orders", headers=cookie) for _ in range(12))
        )
        # A request still in flight holds the cookie of before the check.
        late = await page.get("/orders", headers=cookie)

    assert [answer.status_code for answer in answers] == [200] * 12
    assert late.status_code == 200
    assert site.idp.requests == ["POST /realms/test/token"]
    assert all(SESSION in cookies_set(answer) for answer in [*answers, late])


# The sign-out.


def test_a_sign_out_ends_the_session_here_and_at_the_provider(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    copied = site.browser.cookies[SESSION]

    answer = site.browser.post("/auth/logout", headers=ORIGIN)

    assert answer.status_code == 204
    assert cookies_set(answer)[SESSION].startswith(f"{SESSION}=; ")
    assert site.browser.get("/orders").status_code == 401
    assert site.asked("/revoke") == 1
    # A copy of the cookie lasts until its next check, and no longer.
    thief = TestClient(site.app, base_url=PUBLIC_URL, cookies={SESSION: copied})
    site.minutes_pass(6)
    assert thief.get("/orders").status_code == 401


def test_a_sign_out_from_another_site_is_refused(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])

    assert site.browser.post("/auth/logout").status_code == 403
    assert site.browser.get("/orders").status_code == 200


def test_a_sign_out_survives_a_provider_out_of_reach(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])
    site.idp.down = True

    assert site.browser.post("/auth/logout", headers=ORIGIN).status_code == 204
    assert site.browser.get("/orders").status_code == 401


def test_a_sign_out_of_nobody_is_fine(site: Site) -> None:
    assert site.browser.post("/auth/logout").status_code == 204


# Bearers.


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_a_service_sends_a_bearer(site: Site) -> None:
    site.idp.add_service("billing", "billing secret", groups=["orders-editors"])
    token = httpx2.Client(transport=site.idp.transport).post(
        f"{site.idp.issuer}/token",
        data={"grant_type": "client_credentials"},
        auth=("billing", "billing secret"),
    )

    answer = site.browser.post("/orders", headers=bearer(token.json()["access_token"]))

    assert answer.json() == {"by": "billing", "kind": "service"}


def test_keycloak_names_a_service_by_its_service_account(site: Site) -> None:
    token = site.idp.access_token(
        "f:9", preferred_username="service-account-billing", groups=["orders-editors"]
    )

    assert site.browser.post("/orders", headers=bearer(token)).json() == {
        "by": "service-account-billing",
        "kind": "service",
    }


def test_a_bearer_of_a_person_is_a_person(site: Site) -> None:
    token = site.idp.access_token("00u1", cid="0oa-cli", groups=["orders-editors"])

    assert (
        site.browser.post("/orders", headers=bearer(token)).json()["kind"] == "person"
    )


def test_a_refused_bearer_says_why_and_never_quotes_the_token(site: Site) -> None:
    token = site.idp.access_token("svc", lifetime=-600)

    answer = site.browser.get("/orders", headers=bearer(token))

    assert answer.status_code == 401
    assert answer.json() == {"error": "Unauthenticated", "detail": "token has expired"}
    assert answer.headers["www-authenticate"] == (
        'Bearer error="invalid_token", error_description="token has expired"'
    )


def test_an_id_token_is_no_bearer(site: Site) -> None:
    id_token = site.idp.sign(
        {"iss": site.idp.issuer, "aud": "app", "sub": "person-1", "exp": 9_999_999_999}
    )

    answer = site.browser.get("/orders", headers=bearer(id_token))

    assert answer.json()["detail"] == "token is for another audience"


def test_a_bearer_waits_for_a_provider_out_of_reach(site: Site) -> None:
    site.idp.down = True

    answer = site.browser.get("/orders", headers=bearer(site.idp.access_token("svc")))

    assert answer.status_code == 503
    assert answer.json()["error"] == "ProviderUnavailable"
    assert answer.headers["retry-after"] == "10"


def test_the_session_of_a_refused_bearer_is_nobody_and_never_a_401(site: Site) -> None:
    answer = site.browser.get("/auth/session", headers=bearer("junk"))

    assert answer.status_code == 200
    assert answer.json()["principal"] is None


# Two providers, told apart by settings alone.


def test_okta_and_keycloak_differ_by_settings_alone(tmp_path: Path) -> None:
    okta = StandInProvider(
        "https://example.okta.com/oauth2/aus1", id="okta", audience="api://orders"
    )
    keycloak = StandInProvider(
        "https://keycloak.example.com/realms/apps",
        id="keycloak",
        client_id="orders",
        audience="orders-api",
        roles_claim=("realm_access.roles", "resource_access.{client_id}.roles"),
    )
    policy = tmp_path / "policy.csv"
    policy.write_text(POLICY)

    def both(request: httpx2.Request) -> httpx2.Response:
        idp = okta if request.url.host == "example.okta.com" else keycloak
        return idp.handle(request)

    access = Access(
        Config(
            public_url=PUBLIC_URL,
            policy=policy,
            providers=(okta.provider, keycloak.provider),
            session_secret="s" * 32,
        ),
        transport=httpx2.MockTransport(both),
    )
    browser = TestClient(application(access), base_url=PUBLIC_URL)

    from_okta = okta.access_token("00u1", groups=["orders-viewers"], cid="0oa1")
    realm_role = keycloak.access_token(
        "f:1", realm_access={"roles": ["orders-viewers"]}
    )
    client_role = keycloak.access_token(
        "f:2", resource_access={"orders": {"roles": ["orders-editors"]}}
    )
    another_client = keycloak.access_token(
        "f:3", resource_access={"billing": {"roles": ["orders-editors"]}}
    )

    assert browser.get("/orders", headers=bearer(from_okta)).status_code == 200
    assert browser.get("/orders", headers=bearer(realm_role)).status_code == 200
    assert browser.post("/orders", headers=bearer(client_role)).status_code == 200
    assert browser.post("/orders", headers=bearer(another_client)).status_code == 403
    assert [p["id"] for p in browser.get("/auth/session").json()["providers"]] == [
        "okta",
        "keycloak",
    ]
    sign_in(browser, keycloak, realm_access={"roles": ["orders-editors"]})
    assert browser.get("/me").json()["roles"] == ["orders-editors"]


def test_a_provider_without_a_client_accepts_bearers_and_signs_nobody_in(
    tmp_path: Path,
) -> None:
    idp = StandInProvider()
    policy = tmp_path / "policy.csv"
    policy.write_text(POLICY)
    provider = Provider(id="idp", issuer=idp.issuer, audience="api://app")
    access = Access(
        Config(public_url=PUBLIC_URL, policy=policy, providers=(provider,)),
        transport=idp.transport,
    )
    browser = TestClient(application(access), base_url=PUBLIC_URL)

    token = idp.access_token("svc", groups=["orders-viewers"])

    assert browser.get("/orders", headers=bearer(token)).status_code == 200
    assert browser.get("/auth/session").json()["providers"] == []
    assert browser.get("/auth/login/idp").status_code == 404


# Local mode.

LOCAL_URL = "http://localhost:8000"


def local(tmp_path: Path, *roles: str) -> TestClient:
    policy = tmp_path / "policy.csv"
    policy.write_text(POLICY)
    access = Access(Config(public_url=LOCAL_URL, policy=policy, local_roles=roles))
    return TestClient(application(access), base_url=LOCAL_URL)


def test_local_mode_gives_every_request_its_roles(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    browser = local(tmp_path, "orders-viewers")

    assert "local mode: nobody signs in" in caplog.text
    assert browser.get("/orders").status_code == 200
    assert browser.post("/orders").status_code == 403
    session = browser.get("/auth/session").json()
    assert session["local"] is True
    assert session["principal"]["roles"] == ["orders-viewers"]
    assert session["providers"] == []


def test_local_mode_takes_a_write_from_a_program_and_from_its_own_page(
    tmp_path: Path,
) -> None:
    browser = local(tmp_path, "orders-editors")

    assert browser.post("/orders").status_code == 200
    assert browser.post("/orders", headers={"Origin": LOCAL_URL}).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "http://localhost:3000"},
    ],
)
def test_local_mode_refuses_a_write_from_another_page(
    tmp_path: Path, headers: dict[str, str]
) -> None:
    browser = local(tmp_path, "orders-editors")

    assert browser.post("/orders", headers=headers).json()["error"] == "CrossOrigin"


def test_local_mode_refuses_another_host_name(tmp_path: Path) -> None:
    browser = local(tmp_path, "orders-viewers")

    answer = browser.get("/orders", headers={"Host": "rebound.evil.example:8000"})

    assert answer.status_code == 403
    assert answer.json()["error"] == "WrongHost"


def test_local_mode_names_roles_of_the_policy(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"roles the policy lacks: \['typo'\]"):
        local(tmp_path, "orders-viewers", "typo")
