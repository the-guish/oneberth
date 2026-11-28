# Copyright 2026 The oneberth Authors
# SPDX-License-Identifier: Apache-2.0

"""The check of a bearer token: what is refused, and how the provider's keys
are fetched, kept and done without."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from oneberth_access import _tokens
from oneberth_access._tokens import Bearers, ProviderUnavailable, TokenRefused
from oneberth_access.testing import StandInProvider

Handler = Callable[[httpx2.Request], Any]


def bearers(idp: StandInProvider, handler: Handler | None = None) -> Bearers:
    return Bearers([idp.provider], httpx2.MockTransport(handler or idp.handle))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def raw(header: dict[str, Any], body: dict[str, Any], signature: bytes = b"x") -> str:
    return ".".join(
        [
            b64(json.dumps(header).encode()),
            b64(json.dumps(body).encode()),
            b64(signature),
        ]
    )


async def refusal(checker: Bearers, token: str) -> str:
    with pytest.raises(TokenRefused) as refused:
        await checker.verify(token)
    return str(refused.value)


async def test_accepts_a_valid_token_and_names_its_provider() -> None:
    idp = StandInProvider()

    provider, claims = await bearers(idp).verify(idp.access_token("svc", groups=["a"]))

    assert provider is idp.provider
    assert (claims["sub"], claims["groups"]) == ("svc", ["a"])


async def test_accepts_an_audience_among_several() -> None:
    idp = StandInProvider()
    token = idp.access_token("svc", aud=["account", "api://app"])

    assert (await bearers(idp).verify(token))[1]["sub"] == "svc"


@pytest.mark.parametrize(
    ("claims", "reason"),
    [
        ({"exp": 1_000_000}, "token has expired"),
        ({"nbf": 9_999_999_999}, "token is not valid yet"),
        ({"iat": 9_999_999_999}, "token is not valid yet"),
        ({"aud": "the-browser-client"}, "token is for another audience"),
        ({"aud": None}, "token has no aud claim"),
        ({"iss": "https://evil.example"}, "token is from another issuer"),
        (
            {"iss": "https://idp.example.test/realms/test/"},
            "token is from another issuer",
        ),
        ({"sub": None}, "token has no sub claim"),
        ({"sub": ""}, "token has no sub claim"),
        ({"exp": None}, "token has no exp claim"),
    ],
)
async def test_refuses_a_token_with_bad_claims(
    claims: dict[str, Any], reason: str
) -> None:
    idp = StandInProvider()
    now = int(time.time())
    body = {"iss": idp.issuer, "aud": "api://app", "sub": "svc", "exp": now + 300}
    body = {k: v for k, v in (body | claims).items() if v is not None}

    assert await refusal(bearers(idp), idp.sign(body)) == reason


async def test_refuses_a_token_within_reach_of_no_leeway() -> None:
    idp = StandInProvider()
    checker = bearers(idp)

    assert (await checker.verify(idp.access_token("svc", lifetime=-20)))[1]["sub"]
    assert await refusal(checker, idp.access_token("svc", lifetime=-40)) == (
        "token has expired"
    )


async def test_refuses_a_token_signed_by_another_key() -> None:
    idp, impostor = StandInProvider(), StandInProvider()
    impostor.kid = idp.kid

    assert await refusal(bearers(idp), impostor.access_token("svc")) == (
        "signature does not verify"
    )


async def test_refuses_an_unsigned_token_without_asking_the_provider() -> None:
    idp = StandInProvider()
    body = {"iss": idp.issuer, "aud": "api://app", "sub": "svc", "exp": 9_999_999_999}

    reason = await refusal(
        bearers(idp), raw({"alg": "none", "kid": idp.kid}, body, b"")
    )

    assert reason == "signing algorithm is not allowed"
    assert idp.requests == []


async def test_refuses_the_public_key_used_as_a_shared_secret() -> None:
    idp = StandInProvider()
    pem = idp.key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    body = {"iss": idp.issuer, "aud": "api://app", "sub": "svc", "exp": 9_999_999_999}
    unsigned = raw({"alg": "HS256", "kid": idp.kid}, body).rsplit(".", 1)[0]
    forged = (
        unsigned + "." + b64(hmac.new(pem, unsigned.encode(), hashlib.sha256).digest())
    )

    assert await refusal(bearers(idp), forged) == "signing algorithm is not allowed"


async def test_refuses_an_algorithm_the_key_is_not_for() -> None:
    idp = StandInProvider()
    ec_key = ec.generate_private_key(ec.SECP256R1())
    token = jwt.encode(
        {"iss": idp.issuer, "aud": "api://app", "sub": "svc", "exp": 9_999_999_999},
        ec_key,
        "ES256",
        headers={"kid": idp.kid},
    )

    assert await refusal(bearers(idp), token) == "signing algorithm is not allowed"


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
async def test_refuses_a_key_that_is_too_short() -> None:
    idp = StandInProvider()
    idp.key = rsa.generate_private_key(public_exponent=65537, key_size=1024)

    assert (
        await refusal(bearers(idp), idp.access_token("svc"))
        == "signing key is too weak"
    )


@pytest.mark.parametrize(
    "text",
    ["", "...", "a.b.c", "!!!.@@@.###", "tökén.ünï.cødé", "A" * 100_000],
)
async def test_refuses_text_that_is_no_token_without_asking_the_provider(
    text: str,
) -> None:
    idp = StandInProvider()

    assert await refusal(bearers(idp), text) == "token is malformed"
    assert idp.requests == []


@pytest.mark.parametrize("kid", [None, "", 7, ["k"]])
async def test_refuses_a_token_that_names_no_key(kid: Any) -> None:
    idp = StandInProvider()
    header = {"alg": "RS256"} if kid is None else {"alg": "RS256", "kid": kid}
    body = {"iss": idp.issuer, "aud": "api://app", "sub": "svc", "exp": 9_999_999_999}

    reason = await refusal(bearers(idp), raw(header, body))

    assert reason in ("token names no signing key", "token is malformed")
    assert idp.requests == []


async def test_refuses_an_issuer_that_is_no_text() -> None:
    idp = StandInProvider()
    body = {"iss": [idp.issuer], "aud": "api://app", "sub": "svc", "exp": 9_999_999_999}

    reason = await refusal(bearers(idp), raw({"alg": "RS256", "kid": idp.kid}, body))

    assert reason == "token is from another issuer"
    assert idp.requests == []


async def test_a_provider_without_an_audience_accepts_no_bearer() -> None:
    idp = StandInProvider()
    object.__setattr__(idp.provider, "audience", None)

    assert await refusal(bearers(idp), idp.access_token("svc")) == (
        "token is from another issuer"
    )


# The provider's keys.


async def test_fetches_the_keys_once_and_reuses_them() -> None:
    idp = StandInProvider()
    checker = bearers(idp)

    for _ in range(5):
        await checker.verify(idp.access_token("svc"))

    assert idp.requests == [
        "GET /realms/test/.well-known/openid-configuration",
        "GET /realms/test/jwks",
    ]


async def test_fetches_the_keys_once_when_many_requests_arrive_together() -> None:
    idp = StandInProvider()
    checker = bearers(idp)

    await asyncio.gather(*(checker.verify(idp.access_token("svc")) for _ in range(20)))

    assert len(idp.requests) == 2


async def test_an_unknown_key_id_costs_no_fetch_during_the_cooldown() -> None:
    idp = StandInProvider()
    checker = bearers(idp)
    await checker.verify(idp.access_token("svc"))
    idp.requests.clear()

    for number in range(50):
        forged = idp.sign({"sub": "x", "iss": idp.issuer}, kid=f"forged-{number}")
        assert await refusal(checker, forged) == "signing key is unknown"

    assert idp.requests == []


async def test_picks_up_a_rotated_key_after_the_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idp = StandInProvider()
    checker = bearers(idp)
    await checker.verify(idp.access_token("svc"))
    idp.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    idp.kid = "rotated"

    assert await refusal(checker, idp.access_token("svc")) == "signing key is unknown"
    monkeypatch.setattr(_tokens, "COOLDOWN_SECONDS", 0.0)

    assert (await checker.verify(idp.access_token("svc")))[1]["sub"] == "svc"
    assert idp.requests.count("GET /realms/test/jwks") == 2
    assert idp.requests.count("GET /realms/test/.well-known/openid-configuration") == 1


async def test_fetches_the_keys_again_when_they_are_old() -> None:
    idp = StandInProvider()
    checker = bearers(idp)
    await checker.verify(idp.access_token("svc"))
    keys = checker._by_issuer[idp.issuer][1]
    keys._fetched_at -= _tokens.KEYS_SECONDS

    await checker.verify(idp.access_token("svc"))

    assert idp.requests.count("GET /realms/test/jwks") == 2


async def test_old_keys_do_not_serve_through_an_outage() -> None:
    idp = StandInProvider()
    checker = bearers(idp)
    await checker.verify(idp.access_token("svc"))
    checker._by_issuer[idp.issuer][1]._fetched_at -= _tokens.KEYS_SECONDS
    idp.down = True

    with pytest.raises(ProviderUnavailable):
        await checker.verify(idp.access_token("svc"))


async def test_an_outage_is_not_a_refusal_and_the_provider_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idp = StandInProvider()
    checker = bearers(idp)
    idp.down = True

    for _ in range(5):
        with pytest.raises(ProviderUnavailable):
            await checker.verify(idp.access_token("svc"))
    assert len(idp.requests) == 1

    idp.down = False
    with pytest.raises(ProviderUnavailable):
        await checker.verify(idp.access_token("svc"))
    monkeypatch.setattr(_tokens, "RETRY_SECONDS", 0.0)
    assert (await checker.verify(idp.access_token("svc")))[1]["sub"] == "svc"


async def test_keys_in_hand_serve_through_an_outage() -> None:
    idp = StandInProvider()
    checker = bearers(idp)
    await checker.verify(idp.access_token("svc"))
    idp.down = True

    assert (await checker.verify(idp.access_token("svc")))[1]["sub"] == "svc"


async def test_a_hanging_provider_holds_no_request_longer_than_one_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idp = StandInProvider()
    monkeypatch.setattr(_tokens, "TIMEOUT_SECONDS", 0.2)
    asked = 0

    async def hang(request: httpx2.Request) -> httpx2.Response:
        nonlocal asked
        asked += 1
        await asyncio.sleep(30)
        return httpx2.Response(200)

    checker = bearers(idp, hang)
    started = time.monotonic()

    answers = await asyncio.gather(
        *(checker.verify(idp.access_token("svc")) for _ in range(30)),
        return_exceptions=True,
    )

    assert all(isinstance(answer, ProviderUnavailable) for answer in answers)
    assert time.monotonic() - started < 2
    assert asked == 1


async def test_cuts_off_a_provider_that_answers_byte_by_byte(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idp = StandInProvider()
    monkeypatch.setattr(_tokens, "TIMEOUT_SECONDS", 0.3)

    async def trickle() -> Any:
        for byte in b'{"issuer": "x"}' * 100:
            yield bytes([byte])
            await asyncio.sleep(0.05)

    checker = bearers(idp, lambda request: httpx2.Response(200, content=trickle()))
    started = time.monotonic()

    with pytest.raises(ProviderUnavailable):
        await checker.verify(idp.access_token("svc"))
    assert time.monotonic() - started < 2


async def test_cuts_off_an_answer_that_is_too_large() -> None:
    idp = StandInProvider()
    sent = 0

    async def flood() -> Any:
        nonlocal sent
        for _ in range(10_000):
            sent += 1
            yield b" " * 65_536

    checker = bearers(idp, lambda request: httpx2.Response(200, content=flood()))

    with pytest.raises(ProviderUnavailable):
        await checker.verify(idp.access_token("svc"))
    assert sent < 40


def answering(idp: StandInProvider, **changes: Any) -> Handler:
    """The stand-in, with some of its answers replaced by path."""

    def handle(request: httpx2.Request) -> httpx2.Response:
        for ending, answer in changes.items():
            if request.url.path.endswith(ending.replace("_", "-")):
                assert isinstance(answer, httpx2.Response)
                return answer
        return idp.handle(request)

    return handle


@pytest.mark.parametrize(
    "broken",
    [
        {"openid_configuration": httpx2.Response(500)},
        {"openid_configuration": httpx2.Response(200, text="<html>")},
        {"openid_configuration": httpx2.Response(200, json=["a list"])},
        {
            "openid_configuration": httpx2.Response(
                200, json={"issuer": "https://evil.example"}
            )
        },
        {
            "openid_configuration": httpx2.Response(
                200,
                json={
                    "issuer": "https://idp.example.test/realms/test",
                    "jwks_uri": "http://idp.example.test/realms/test/jwks",
                },
            )
        },
        {
            "openid_configuration": httpx2.Response(
                200,
                json={"issuer": "https://idp.example.test/realms/test", "jwks_uri": 7},
            )
        },
        {"jwks": httpx2.Response(404)},
        {"jwks": httpx2.Response(200, json={"keys": []})},
        {"jwks": httpx2.Response(200, json={"keys": "none"})},
        {
            "jwks": httpx2.Response(
                302, headers={"Location": "https://evil.example/jwks"}
            )
        },
    ],
    ids=[
        "discovery fails",
        "discovery is no JSON",
        "discovery is no object",
        "discovery names another issuer",
        "keys over http for an https issuer",
        "no jwks_uri",
        "keys are missing",
        "no key",
        "keys are no list",
        "keys redirect",
    ],
)
async def test_a_provider_that_answers_nonsense_is_an_outage(
    broken: dict[str, httpx2.Response],
) -> None:
    idp = StandInProvider()
    checker = bearers(idp, answering(idp, **broken))

    with pytest.raises(ProviderUnavailable):
        await checker.verify(idp.access_token("svc"))


async def test_never_trusts_a_shared_secret_or_an_encryption_key_of_the_key_set() -> (
    None
):
    idp = StandInProvider()
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signing = RSAAlgorithm.to_jwk(idp.key.public_key(), as_dict=True) | {
        "kid": idp.kid,
        "use": "sig",
    }
    encryption = RSAAlgorithm.to_jwk(other.public_key(), as_dict=True) | {
        "kid": "enc",
        "use": "enc",
    }
    secret = {"kty": "oct", "kid": "sym", "k": b64(b"0" * 32), "alg": "HS256"}
    keys = httpx2.Response(200, json={"keys": [signing, encryption, secret]})
    checker = bearers(idp, answering(idp, jwks=keys))
    body = {"iss": idp.issuer, "aud": "api://app", "sub": "svc", "exp": 9_999_999_999}

    by_encryption_key = jwt.encode(body, other, "RS256", headers={"kid": "enc"})
    by_secret = jwt.encode(body, b"0" * 32, "HS256", headers={"kid": "sym"})

    assert (await checker.verify(idp.access_token("svc")))[1]["sub"] == "svc"
    assert await refusal(checker, by_encryption_key) == "signing key is unknown"
    assert await refusal(checker, by_secret) == "signing algorithm is not allowed"


async def test_reads_an_elliptic_curve_key() -> None:
    idp = StandInProvider()
    ec_key = ec.generate_private_key(ec.SECP256R1())
    jwk = ECAlgorithm.to_jwk(ec_key.public_key(), as_dict=True) | {
        "kid": "ec",
        "use": "sig",
    }
    keys = httpx2.Response(200, json={"keys": [jwk]})
    checker = bearers(idp, answering(idp, jwks=keys))
    body = {"iss": idp.issuer, "aud": "api://app", "sub": "svc", "exp": 9_999_999_999}

    token = jwt.encode(body, ec_key, "ES256", headers={"kid": "ec"})

    assert (await checker.verify(token))[1]["sub"] == "svc"
