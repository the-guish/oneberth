# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""An application on oneberth-access, signed in through the stand-in identity
provider.

The browser's sign-in, the session and its checks with the identity provider,
and the checks on a request, through FastAPI's test client. Nothing leaves the
process.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Annotated, Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import OctKey

from oneberth_access import Access, Config, Principal, read_roles, require, signed_in
from oneberth_access._cookies import Seal
from oneberth_access.testing import StandInIdentityProvider, sign_in

PUBLIC_URL = "https://orders.example.com"
SESSION = "__Host-Http-oneberth_access"
LOGIN = "__Host-Http-oneberth_access_login"
ORIGIN = {"Origin": PUBLIC_URL}
ROLES = read_roles(
    {
        "roles": {
            "editor": {
                "permissions": ["orders:read", "orders:write"],
                "groups": ["orders-editors"],
            },
            "viewer": {
                "permissions": ["orders:read"],
                "groups": ["orders-viewers", "staff"],
            },
        }
    }
)


class Site:
    """An application, its stand-in identity provider, and a browser."""

    def __init__(self, idp: StandInIdentityProvider | None = None, **settings: Any):
        self.idp = idp or StandInIdentityProvider()
        self.ahead = 0.0
        self.access = Access(
            self.idp.config(PUBLIC_URL, **({"roles": ROLES} | settings)),
            transport=self.idp.transport,
            clock=lambda: time.time() + self.ahead,
        )
        self.app = application(self.access)
        self.browser = TestClient(self.app, base_url=PUBLIC_URL)

    def minutes_pass(self, minutes: float) -> None:
        self.ahead += minutes * 60

    def asked(self, path: str) -> int:
        return sum(request.endswith(path) for request in self.idp.requests)

    def roles(self) -> list[str]:
        roles: list[str] = self.browser.get("/me").json()["roles"]
        return roles

    def sealed_session(self) -> dict[str, Any]:
        """What the session cookie holds, opened with the application's key."""
        seal = Seal(self.access.config.session_secret)
        opened = seal.open("session", self.browser.cookies[SESSION], 3600)
        assert opened is not None
        return opened


def application(access: Access) -> FastAPI:
    app = FastAPI()
    access.install(app)

    @app.get("/orders", dependencies=[Depends(signed_in)])
    async def orders() -> list[str]:
        return ["first"]

    @app.post("/orders")
    async def add(who: Annotated[Principal, Depends(signed_in)]) -> Any:
        return {"by": who.name}

    @app.get("/me")
    async def me(who: Annotated[Principal, Depends(signed_in)]) -> Any:
        return {
            "subject": who.subject,
            "roles": sorted(who.roles),
            "permissions": sorted(who.permissions),
            "email": who.email,
            "name": who.name,
        }

    @app.get("/drafts")
    async def drafts(
        who: Annotated[Principal, Depends(require("orders:write"))],
    ) -> Any:
        return {"by": who.name}

    @app.get("/typo", dependencies=[Depends(require("orders:wirte"))])
    async def typo() -> None: ...

    @app.get("/open")
    async def unguarded() -> str:
        return "open"

    return app


@pytest.fixture
def site() -> Site:
    return Site()


def cookies_set(response: httpx2.Response) -> dict[str, str]:
    return {c.split("=", 1)[0]: c for c in response.headers.get_list("set-cookie")}


# The sign-in.


def test_the_login_sends_the_browser_to_the_identity_provider(site: Site) -> None:
    login = site.browser.get("/auth/login", follow_redirects=False)

    assert login.status_code == 302
    url = urlsplit(login.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{site.idp.issuer}/authorize"
    assert query["response_type"] == "code"
    assert query["client_id"] == "app"
    assert query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == f"{PUBLIC_URL}/auth/callback"
    assert query["scope"] == "openid profile email"
    assert {"state", "nonce", "code_challenge"} <= set(query)
    assert "client_secret" not in login.headers["location"]


def test_the_redirect_uri_comes_from_the_configuration_not_the_host(site: Site) -> None:
    login = site.browser.get(
        "/auth/login", headers={"Host": "evil.example"}, follow_redirects=False
    )

    query = parse_qs(urlsplit(login.headers["location"]).query)
    assert query["redirect_uri"] == [f"{PUBLIC_URL}/auth/callback"]


def test_the_routes_name_no_identity_provider(site: Site) -> None:
    assert site.browser.get("/auth/login/idp").status_code == 404
    assert site.browser.get("/auth/callback/idp").status_code == 404


def test_a_sign_in_sets_a_sealed_cookie_and_returns_to_the_application(
    site: Site,
) -> None:
    callback = sign_in(site.browser, site.idp, return_to="/app?tab=2")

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
    login = site.browser.get("/auth/login", follow_redirects=False)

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


def test_the_session_says_who_is_asking(site: Site) -> None:
    before = site.browser.get("/auth/session")
    sign_in(
        site.browser,
        site.idp,
        groups=["orders-editors"],
        name="Ada",
        email="ada@example.com",
        email_verified=True,
    )
    after = site.browser.get("/auth/session")

    assert before.status_code == 200
    assert before.json() == {"principal": None}
    assert before.headers["cache-control"] == "no-store"
    assert after.headers["cache-control"] == "no-store"
    assert after.json() == {
        "principal": {
            "subject": "person-1",
            "issuer": site.idp.issuer,
            "name": "Ada",
            "email": "ada@example.com",
            "roles": ["editor"],
            "permissions": ["orders:read", "orders:write"],
        }
    }


def test_the_groups_of_the_id_token_give_the_roles(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors", "Everyone", 7, ""])

    me = site.browser.get("/me").json()
    assert (me["roles"], me["permissions"]) == (
        ["editor"],
        ["orders:read", "orders:write"],
    )


def test_a_person_without_groups_is_signed_in_with_no_role(site: Site) -> None:
    sign_in(site.browser, site.idp)

    assert site.roles() == []
    assert site.browser.get("/orders").status_code == 200


def test_every_signed_in_person_holds_the_default_role() -> None:
    roles = read_roles(
        {
            "default_role": "user",
            "roles": {
                "user": {"permissions": ["own:read"]},
                "manager": {"permissions": ["all:read"], "groups": ["managers"]},
            },
        }
    )
    site = Site(roles=roles)

    sign_in(site.browser, site.idp, groups=["managers"])
    assert site.roles() == ["manager", "user"]
    other = TestClient(site.app, base_url=PUBLIC_URL)
    sign_in(other, site.idp, sub="person-2")
    assert other.get("/me").json()["permissions"] == ["own:read"]


def test_the_session_keeps_only_the_groups_that_give_a_role(site: Site) -> None:
    many = [f"group-{n}" for n in range(500)]
    callback = sign_in(site.browser, site.idp, groups=[*many, "orders-viewers"])

    assert callback.status_code == 303
    assert site.sealed_session()["groups"] == ["orders-viewers"]
    assert site.roles() == ["viewer"]


def test_the_groups_are_found_at_the_configured_claim() -> None:
    idp = StandInIdentityProvider(groups_claim="realm_access.roles")
    site = Site(idp)

    sign_in(
        site.browser,
        idp,
        groups=["elsewhere"],
        realm_access={"roles": ["orders-viewers"]},
    )

    assert site.roles() == ["viewer"]


def test_an_unverified_email_is_not_an_email(site: Site) -> None:
    sign_in(site.browser, site.idp, email="ada@example.com")

    assert site.browser.get("/me").json()["email"] is None


def test_a_callback_without_the_browser_that_started_it_is_refused(site: Site) -> None:
    login = site.browser.get("/auth/login", follow_redirects=False)
    callback = site.idp.authorize(login.headers["location"])
    another_browser = TestClient(site.app, base_url=PUBLIC_URL)

    answer = another_browser.get(callback, follow_redirects=False)

    assert answer.status_code == 400
    assert answer.json()["error"] == "SignInFailed"
    assert SESSION not in another_browser.cookies


def test_a_callback_is_used_once(site: Site) -> None:
    login = site.browser.get("/auth/login", follow_redirects=False)
    callback = site.idp.authorize(login.headers["location"])
    assert site.browser.get(callback, follow_redirects=False).status_code == 303
    site.browser.cookies.delete(SESSION)

    assert site.browser.get(callback, follow_redirects=False).status_code == 400
    assert SESSION not in site.browser.cookies


def test_a_refusal_at_the_identity_provider_is_no_sign_in(site: Site) -> None:
    site.browser.get("/auth/login", follow_redirects=False)

    answer = site.browser.get("/auth/callback?error=access_denied&state=x")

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
    impostor = StandInIdentityProvider()
    impostor.kid = site.idp.kid
    login = site.browser.get("/auth/login", follow_redirects=False)
    callback = site.idp.authorize(login.headers["location"])
    site.idp.sign = impostor.sign  # type: ignore[method-assign]

    assert site.browser.get(callback, follow_redirects=False).status_code == 400
    assert SESSION not in site.browser.cookies


def test_an_id_token_signed_with_the_client_secret_is_no_sign_in() -> None:
    site = Site(
        StandInIdentityProvider(client_secret="a client secret of 32 bytes....")
    )
    secret = OctKey.import_key(site.idp.identity_provider.client_secret.encode())
    login = site.browser.get("/auth/login", follow_redirects=False)
    callback = site.idp.authorize(login.headers["location"])

    def with_the_secret(claims: Mapping[str, Any], **headers: Any) -> str:
        return jwt.encode({"alg": "HS256"}, dict(claims), secret)

    site.idp.sign = with_the_secret  # type: ignore[method-assign]

    assert site.browser.get(callback, follow_redirects=False).status_code == 400
    assert SESSION not in site.browser.cookies


def test_an_identity_provider_that_names_another_issuer_signs_nobody_in() -> None:
    idp = StandInIdentityProvider()
    idp.metadata = lambda: {"issuer": "https://evil.example"}  # type: ignore[method-assign]
    site = Site(idp)

    assert site.browser.get("/auth/login").status_code == 503


def test_an_identity_provider_out_of_reach_signs_nobody_in(site: Site) -> None:
    site.idp.down = True

    answer = site.browser.get("/auth/login")

    assert answer.status_code == 503
    assert answer.json() == {
        "error": "IdentityProviderUnavailable",
        "detail": "the identity provider is out of reach",
    }


def test_a_cookie_sealed_with_another_secret_is_no_session(site: Site) -> None:
    sign_in(site.browser, site.idp)
    other = Site(site.idp)

    other.browser.cookies.set(SESSION, site.browser.cookies[SESSION])

    assert other.browser.get("/orders").status_code == 401


def test_a_session_of_another_issuer_is_no_session(site: Site) -> None:
    sign_in(site.browser, site.idp)
    moved = StandInIdentityProvider("https://idp.example.test/realms/other")
    access = Access(
        Config(
            public_url=PUBLIC_URL,
            identity_provider=moved.identity_provider,
            session_secret=site.access.config.session_secret,
        ),
        transport=moved.transport,
    )
    later = TestClient(application(access), base_url=PUBLIC_URL)

    later.cookies.set(SESSION, site.browser.cookies[SESSION])

    assert later.get("/orders").status_code == 401
    assert later.get("/auth/session").json() == {"principal": None}
    assert later.post("/auth/logout", headers=ORIGIN).status_code == 204
    assert moved.requests == []


def test_a_sign_in_cookie_is_no_session(site: Site) -> None:
    site.browser.get("/auth/login", follow_redirects=False)

    site.browser.cookies.set(SESSION, site.browser.cookies[LOGIN])

    assert site.browser.get("/orders").status_code == 401


# Who may call.


def test_nobody_is_answered_401(site: Site) -> None:
    answer = site.browser.get("/orders")

    assert answer.status_code == 401
    assert answer.json() == {"error": "Unauthenticated", "detail": "sign in first"}
    assert "www-authenticate" not in answer.headers
    assert site.browser.get("/open").json() == "open"


def test_an_authorization_header_is_no_session(site: Site) -> None:
    token = site.idp.sign({"iss": site.idp.issuer, "sub": "svc", "aud": "app"})

    answer = site.browser.get("/orders", headers={"Authorization": f"Bearer {token}"})

    assert answer.status_code == 401
    assert site.idp.requests == []


def test_signed_in_needs_the_application_installed() -> None:
    app = FastAPI()

    @app.get("/orders", dependencies=[Depends(signed_in)])
    async def orders() -> None: ...

    @app.get("/drafts", dependencies=[Depends(require("orders:write"))])
    async def drafts() -> None: ...

    with pytest.raises(RuntimeError, match=r"signed_in needs Access\.install"):
        TestClient(app).get("/orders")
    with pytest.raises(RuntimeError, match=r"require needs Access\.install"):
        TestClient(app).get("/drafts")


# The permissions.


def test_require_gives_the_principal_to_a_role_that_holds_the_permission(
    site: Site,
) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors"], name="Ada")

    answer = site.browser.get("/drafts")

    assert answer.status_code == 200
    assert answer.json() == {"by": "Ada"}


def test_require_answers_403_to_a_person_without_the_permission(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"])

    answer = site.browser.get("/drafts")

    assert answer.status_code == 403
    assert answer.json() == {
        "error": "Forbidden",
        "detail": "this needs the permission orders:write",
    }


def test_require_answers_401_to_nobody(site: Site) -> None:
    answer = site.browser.get("/drafts")

    assert answer.status_code == 401
    assert answer.json()["error"] == "Unauthenticated"


def test_require_warns_once_of_a_permission_no_role_holds(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    sign_in(site.browser, site.idp, groups=["orders-editors"])

    answers = [site.browser.get("/typo").status_code for _ in range(3)]
    site.browser.get("/drafts")

    assert answers == [403] * 3
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warnings == [
        "require('orders:wirte'): no role of the roles file holds this permission, "
        "so every request for it is refused"
    ]


def test_without_a_roles_file_require_refuses_everybody(
    caplog: pytest.LogCaptureFixture,
) -> None:
    site = Site(roles=read_roles({}))
    sign_in(site.browser, site.idp, groups=["orders-editors"])

    assert site.browser.get("/drafts").status_code == 403
    assert site.browser.get("/orders").status_code == 200
    assert "require('orders:write')" in caplog.text


@pytest.mark.parametrize("permission", ["", None])
def test_require_needs_a_permission(permission: Any) -> None:
    with pytest.raises(ValueError, match="require needs a permission"):
        require(permission)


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
    sign_in(site.browser, site.idp)

    for method in ("POST", "PUT", "PATCH", "DELETE"):
        answer = site.browser.request(method, "/orders", headers=headers)
        assert answer.status_code == 403, method
        assert answer.json()["error"] == "CrossOrigin"


def test_a_write_from_the_applications_own_origin_passes(site: Site) -> None:
    sign_in(site.browser, site.idp, name="Ada")

    for headers in (ORIGIN, ORIGIN | {"Sec-Fetch-Site": "same-origin"}):
        assert site.browser.post("/orders", headers=headers).json() == {"by": "Ada"}


def test_a_write_without_the_cookie_is_routed(site: Site) -> None:
    answer = site.browser.post("/orders", headers={"Origin": "https://evil.example"})

    assert answer.status_code == 401
    assert answer.json()["error"] == "Unauthenticated"


# The session, as it ages.


def test_a_fresh_session_asks_the_identity_provider_nothing(site: Site) -> None:
    sign_in(site.browser, site.idp)
    site.idp.requests.clear()
    site.minutes_pass(4)

    for _ in range(5):
        assert site.browser.get("/orders").status_code == 200

    assert site.idp.requests == []


def test_an_aged_session_is_checked_with_the_identity_provider_once(
    site: Site,
) -> None:
    sign_in(site.browser, site.idp)
    site.minutes_pass(6)

    first = site.browser.get("/orders")
    for _ in range(5):
        assert site.browser.get("/orders").status_code == 200

    assert first.status_code == 200
    assert "SameSite=Strict" in cookies_set(first)[SESSION]
    assert site.asked("/token") == 2  # the sign-in, and one check


def test_a_check_brings_what_the_identity_provider_says_now(site: Site) -> None:
    sign_in(site.browser, site.idp, groups=["orders-viewers"], name="Ada")

    assert site.browser.get("/drafts").status_code == 403
    site.idp.change("person-1", groups=["orders-editors"], name="Ada L.")
    site.minutes_pass(6)

    assert site.roles() == ["editor"]
    assert site.browser.get("/drafts").status_code == 200
    assert site.browser.post("/orders", headers=ORIGIN).json()["by"] == "Ada L."
    site.idp.change("person-1", groups=[])
    site.minutes_pass(6)
    assert site.roles() == []
    assert site.browser.get("/drafts").status_code == 403


def test_a_session_the_identity_provider_ended_ends_here_at_the_next_check(
    site: Site,
) -> None:
    sign_in(site.browser, site.idp)
    site.idp.end_sessions("person-1")
    assert site.browser.get("/orders").status_code == 200

    site.minutes_pass(6)
    answer = site.browser.get("/orders")

    assert answer.status_code == 401
    assert cookies_set(answer)[SESSION].startswith(f"{SESSION}=; ")
    assert SESSION not in site.browser.cookies


def test_a_session_serves_while_the_identity_provider_is_out_of_reach(
    site: Site,
) -> None:
    sign_in(site.browser, site.idp)
    site.idp.down = True
    site.minutes_pass(6)
    site.idp.requests.clear()

    for _ in range(5):
        assert site.browser.get("/orders").status_code == 200

    # Then the identity provider is left alone for a moment.
    assert len(site.idp.requests) == 1


def test_a_session_serves_while_the_identity_provider_says_try_later() -> None:
    idp = StandInIdentityProvider()
    site = Site(idp)
    sign_in(site.browser, idp)
    busy = httpx2.Response(400, json={"error": "temporarily_unavailable"})
    idp.transport.handler = lambda request: busy
    site.minutes_pass(6)

    assert site.browser.get("/orders").status_code == 200
    assert SESSION in site.browser.cookies


def test_a_session_ends_after_its_hours_whatever_the_identity_provider_says() -> None:
    site = Site(session_hours=1)
    sign_in(site.browser, site.idp)

    site.minutes_pass(59)
    assert site.browser.get("/orders").status_code == 200
    site.minutes_pass(2)

    assert site.browser.get("/orders").status_code == 401


def test_a_session_without_a_refresh_token_is_never_checked(site: Site) -> None:
    site.idp.refresh_tokens = False
    sign_in(site.browser, site.idp)
    site.idp.requests.clear()
    site.minutes_pass(60)

    assert site.browser.get("/orders").status_code == 200
    assert site.idp.requests == []


def test_a_refresh_that_names_another_person_ends_the_session(site: Site) -> None:
    sign_in(site.browser, site.idp)
    site.idp.change("person-1", sub="person-2")
    site.minutes_pass(6)

    assert site.browser.get("/orders").status_code == 401


def test_a_refresh_with_a_forged_id_token_ends_the_session(site: Site) -> None:
    sign_in(site.browser, site.idp)
    impostor = StandInIdentityProvider()
    impostor.kid = site.idp.kid
    site.idp.sign = impostor.sign  # type: ignore[method-assign]
    site.minutes_pass(6)

    assert site.browser.get("/orders").status_code == 401
    assert SESSION not in site.browser.cookies


def test_a_session_too_large_for_a_cookie_is_kept_without_its_refresh_token(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    site.idp.refresh_token_bytes = 4000

    callback = sign_in(site.browser, site.idp)

    assert len(cookies_set(callback)[SESSION]) < 4096
    assert "does not fit a cookie with its refresh token" in caplog.text
    site.idp.requests.clear()
    site.minutes_pass(6)
    assert site.browser.get("/orders").status_code == 200
    assert site.idp.requests == []


async def test_the_requests_of_one_page_cost_one_check(site: Site) -> None:
    sign_in(site.browser, site.idp)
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


def test_a_sign_out_ends_the_session_here_and_at_the_identity_provider(
    site: Site,
) -> None:
    sign_in(site.browser, site.idp)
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
    sign_in(site.browser, site.idp)

    assert site.browser.post("/auth/logout").status_code == 403
    assert site.browser.get("/orders").status_code == 200


def test_a_sign_out_survives_an_identity_provider_out_of_reach(site: Site) -> None:
    sign_in(site.browser, site.idp)
    site.idp.down = True

    assert site.browser.post("/auth/logout", headers=ORIGIN).status_code == 204
    assert site.browser.get("/orders").status_code == 401


def test_a_sign_out_of_nobody_is_fine(site: Site) -> None:
    assert site.browser.post("/auth/logout").status_code == 204


# Okta and Keycloak, told apart by settings alone.


@pytest.mark.parametrize(
    ("issuer", "groups_claim", "claims"),
    [
        ("https://example.okta.com/oauth2/aus1", "groups", {"groups": ["staff"]}),
        (
            "https://keycloak.example.com/realms/apps",
            "realm_access.roles",
            {"realm_access": {"roles": ["staff"]}},
        ),
    ],
)
def test_okta_and_keycloak_differ_by_settings_alone(
    issuer: str, groups_claim: str, claims: dict[str, Any]
) -> None:
    idp = StandInIdentityProvider(issuer, groups_claim=groups_claim)
    site = Site(idp)

    sign_in(site.browser, idp, **claims)

    me = site.browser.get("/auth/session").json()["principal"]
    assert me["issuer"] == issuer
    assert me["roles"] == ["viewer"]
