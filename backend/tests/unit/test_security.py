"""Passwords, access tokens, refresh tokens and the signed client IP, without a server."""

import base64
import hashlib
import json
import random
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import jwt
import pytest

from verve.core.clock import FrozenClock, SystemClock
from verve.core.config import AppProfile
from verve.core.errors import Unauthorized
from verve.core.ids import IdFactory
from verve.core.security import (
    ACCESS_REJECTED,
    BEARER_CHALLENGE,
    JWT_AUDIENCE,
    JWT_ISSUER,
    REQUIRED_CLAIMS,
    PasswordHasher,
    Principal,
    Role,
    client_ip_clock,
    decode_access_token,
    encode_access_token,
    hash_refresh_token,
    new_refresh_token,
    sign_client_ip,
    successor_refresh_token,
    verify_client_ip,
)

ANCHOR = date(2026, 10, 26)
# A real date long after the anchor, as on a stack frozen at the anchor date.
REAL_NOW = datetime(2027, 6, 1, 4, 30, tzinfo=UTC)
FIFTEEN_MINUTES = timedelta(minutes=15)
PRINCIPAL = Principal(
    user_id=uuid.UUID("01a17678-0000-7000-8000-000000000001"),
    employee_id=uuid.UUID("01a17678-0000-7000-8000-000000000002"),
    role=Role.MANAGER,
    session_id=uuid.UUID("01a17678-0000-7000-8000-000000000003"),
)
IP = "203.0.113.7"


def cheap_hasher(time_cost: int = 1) -> PasswordHasher:
    # The production cost (about 55 ms a hash) is checked once; other tests hash cheaply.
    return PasswordHasher(time_cost=time_cost, memory_cost_kib=8, parallelism=1)


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(ANCHOR)


@pytest.fixture
def secret() -> str:
    return secrets.token_urlsafe(48)


def issue(clock: FrozenClock, secret: str, principal: Principal = PRINCIPAL) -> str:
    ids = IdFactory(clock, random.Random(1), "test")
    token, _ = encode_access_token(principal, clock=clock, ids=ids, secret=secret)
    return token


def claims_of(token: str) -> dict[str, Any]:
    return jwt.decode(token, options={"verify_signature": False})


def signed(claims: dict[str, Any], secret: str, algorithm: str = "HS256") -> str:
    return jwt.encode(claims, secret, algorithm=algorithm)


def rejected(token: str, clock: FrozenClock, secret: str) -> Unauthorized:
    with pytest.raises(Unauthorized) as excinfo:
        decode_access_token(token, clock=clock, secret=secret)
    return excinfo.value


def test_passwords_are_hashed_with_argon2id_at_the_production_cost() -> None:
    password_hash = PasswordHasher().hash_password("correct horse battery staple")

    assert password_hash.startswith("$argon2id$v=19$m=47104,t=4,p=2$")


def test_a_password_matches_its_hash_and_nothing_else() -> None:
    hasher = cheap_hasher()
    password_hash = hasher.hash_password("correct horse battery staple")

    assert hasher.verify_password("correct horse battery staple", password_hash) == (True, None)
    assert hasher.verify_password("Correct horse battery staple", password_hash) == (False, None)


def test_equivalent_unicode_forms_of_a_password_match() -> None:
    hasher = cheap_hasher()
    composed = "caf\u00e9 au lait, s'il vous pla\u00eet"
    decomposed = "cafe\u0301 au lait, s'il vous plai\u0302t"

    password_hash = hasher.hash_password(composed)

    assert hasher.verify_password(decomposed, password_hash) == (True, None)
    assert hasher.verify_password("cafe au lait, s'il vous plait", password_hash) == (False, None)


def test_hashes_are_salted() -> None:
    hasher = cheap_hasher()

    first = hasher.hash_password("correct horse battery staple")
    second = hasher.hash_password("correct horse battery staple")

    assert first != second
    assert hasher.verify_password("correct horse battery staple", second)[0]


def test_an_unknown_user_is_checked_against_a_dummy_hash_and_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hasher = cheap_hasher()
    checked: list[str] = []
    verify = hasher._hash.verify

    def recording_verify(password: str, password_hash: str) -> bool:
        checked.append(password_hash)
        return verify(password, password_hash)

    monkeypatch.setattr(hasher._hash, "verify", recording_verify)

    # Even the dummy hash's own password must not sign anyone in.
    assert hasher.verify_password("any password at all", None) == (False, None)
    assert len(checked) == 1
    assert checked[0].startswith("$argon2id$")


def test_a_hash_made_with_older_parameters_is_replaced_on_sign_in() -> None:
    old_hash = cheap_hasher(time_cost=1).hash_password("correct horse battery staple")
    hasher = cheap_hasher(time_cost=2)

    matches, new_hash = hasher.verify_password("correct horse battery staple", old_hash)

    assert matches
    assert new_hash is not None
    assert "t=2" in new_hash
    assert hasher.verify_password("correct horse battery staple", new_hash) == (True, None)


def test_a_wrong_password_never_offers_a_new_hash() -> None:
    old_hash = cheap_hasher(time_cost=1).hash_password("correct horse battery staple")

    assert cheap_hasher(time_cost=2).verify_password("wrong", old_hash) == (False, None)


def test_an_access_token_round_trips_the_principal(clock: FrozenClock, secret: str) -> None:
    token = issue(clock, secret)

    assert decode_access_token(token, clock=clock, secret=secret) == PRINCIPAL


def test_a_principal_without_employee_or_session_round_trips(
    clock: FrozenClock, secret: str
) -> None:
    principal = Principal(user_id=uuid.uuid4(), employee_id=None, role=Role.ADMIN)

    token = issue(clock, secret, principal)

    assert decode_access_token(token, clock=clock, secret=secret) == principal


def test_access_tokens_carry_the_standard_claims_and_last_fifteen_minutes(
    clock: FrozenClock, secret: str
) -> None:
    ids = IdFactory(clock, random.Random(1), "test")
    issued_at = clock.now()

    token, expires_at = encode_access_token(PRINCIPAL, clock=clock, ids=ids, secret=secret)

    claims = claims_of(token)
    assert jwt.get_unverified_header(token)["alg"] == "HS256"
    assert claims["iss"] == JWT_ISSUER
    assert claims["aud"] == JWT_AUDIENCE
    assert claims["sub"] == str(PRINCIPAL.user_id)
    assert claims["role"] == "manager"
    assert claims["emp"] == str(PRINCIPAL.employee_id)
    assert claims["sid"] == str(PRINCIPAL.session_id)
    assert uuid.UUID(claims["jti"]).version == 7
    assert claims["exp"] - claims["iat"] == FIFTEEN_MINUTES.total_seconds()
    assert expires_at == datetime.fromtimestamp(claims["exp"], UTC)
    assert expires_at - issued_at <= FIFTEEN_MINUTES


def test_each_access_token_has_its_own_id(clock: FrozenClock, secret: str) -> None:
    assert claims_of(issue(clock, secret))["jti"] != claims_of(issue(clock, secret))["jti"]


def test_an_expired_token_is_accepted_for_30_seconds_of_clock_skew(
    clock: FrozenClock, secret: str
) -> None:
    token = issue(clock, secret)

    clock.advance(FIFTEEN_MINUTES + timedelta(seconds=29))
    assert decode_access_token(token, clock=clock, secret=secret) == PRINCIPAL

    clock.advance(timedelta(seconds=1))
    error = rejected(token, clock, secret)
    assert error.detail == ACCESS_REJECTED
    assert error.headers == BEARER_CHALLENGE


def test_a_token_from_a_clock_up_to_30_seconds_ahead_is_accepted(
    clock: FrozenClock, secret: str
) -> None:
    ahead = FrozenClock(ANCHOR)
    ahead.advance(timedelta(seconds=30))

    token = issue(ahead, secret)

    assert decode_access_token(token, clock=clock, secret=secret) == PRINCIPAL


def test_a_token_issued_further_in_the_future_is_rejected(clock: FrozenClock, secret: str) -> None:
    ahead = FrozenClock(ANCHOR)
    ahead.advance(timedelta(seconds=31))

    rejected(issue(ahead, secret), clock, secret)


def test_a_token_signed_with_another_key_is_rejected(clock: FrozenClock, secret: str) -> None:
    rejected(issue(clock, secrets.token_urlsafe(48)), clock, secret)


@pytest.mark.parametrize(
    ("claim", "value"), [("aud", "another-api"), ("iss", "someone-else")], ids=["aud", "iss"]
)
def test_a_token_for_another_audience_or_issuer_is_rejected(
    clock: FrozenClock, secret: str, claim: str, value: str
) -> None:
    claims = claims_of(issue(clock, secret)) | {claim: value}

    rejected(signed(claims, secret), clock, secret)


def test_an_unsigned_token_is_rejected(clock: FrozenClock, secret: str) -> None:
    def part(value: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    claims = claims_of(issue(clock, secret))
    unsigned = f"{part({'alg': 'none', 'typ': 'JWT'})}.{part(claims)}."

    rejected(unsigned, clock, secret)


def test_a_token_signed_with_another_algorithm_is_rejected(clock: FrozenClock, secret: str) -> None:
    claims = claims_of(issue(clock, secret))

    rejected(signed(claims, secret, algorithm="HS512"), clock, secret)


@pytest.mark.parametrize("claim", REQUIRED_CLAIMS)
def test_a_token_missing_a_required_claim_is_rejected(
    clock: FrozenClock, secret: str, claim: str
) -> None:
    claims = claims_of(issue(clock, secret))
    del claims[claim]

    rejected(signed(claims, secret), clock, secret)


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("sub", "not-a-uuid"),
        ("emp", "not-a-uuid"),
        ("emp", 42),
        ("sid", ["a", "list"]),
        ("role", "superuser"),
        ("exp", "tomorrow"),
        ("iat", None),
    ],
)
def test_a_token_with_a_malformed_claim_is_rejected(
    clock: FrozenClock, secret: str, claim: str, value: object
) -> None:
    claims = claims_of(issue(clock, secret)) | {claim: value}

    rejected(signed(claims, secret), clock, secret)


@pytest.mark.parametrize("token", ["", "not-a-token", "a.b.c", "Bearer x.y.z"])
def test_garbage_is_rejected(clock: FrozenClock, secret: str, token: str) -> None:
    rejected(token, clock, secret)


def test_refresh_tokens_are_long_random_and_url_safe() -> None:
    tokens = {new_refresh_token() for _ in range(100)}

    assert len(tokens) == 100
    for token in tokens:
        assert len(token) == 43
        assert set(token) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def test_only_the_sha256_of_a_refresh_token_is_stored() -> None:
    token = new_refresh_token()

    assert hash_refresh_token(token) == hashlib.sha256(token.encode()).digest()
    assert len(hash_refresh_token(token)) == 32


def test_a_token_always_rotates_to_the_same_successor(secret: str) -> None:
    token = new_refresh_token()

    successor = successor_refresh_token(token, secret=secret)

    assert successor == successor_refresh_token(token, secret=secret)
    assert successor != token
    assert len(successor) == 43
    assert "=" not in successor


def test_successors_depend_on_the_token_and_the_key(secret: str) -> None:
    token = new_refresh_token()
    successor = successor_refresh_token(token, secret=secret)

    assert successor_refresh_token(new_refresh_token(), secret=secret) != successor
    assert successor_refresh_token(token, secret=secrets.token_urlsafe(48)) != successor
    # A chain of rotations never comes back to an earlier token.
    assert successor_refresh_token(successor, secret=secret) not in {token, successor}


@pytest.mark.parametrize("ip", [IP, "2001:db8::7"])
def test_a_freshly_signed_client_ip_verifies(clock: FrozenClock, secret: str, ip: str) -> None:
    signature = sign_client_ip(ip, secret=secret, at=clock.now())

    assert verify_client_ip(ip, signature, secret=secret, clock=clock)


def test_the_signature_has_a_timestamp_and_a_hex_mac(clock: FrozenClock, secret: str) -> None:
    at = clock.now()

    signature = sign_client_ip(IP, secret=secret, at=at)

    timestamp, mac = signature.split(",")
    assert timestamp == f"t={int(at.timestamp())}"
    assert mac.startswith("v1=")
    assert len(mac.removeprefix("v1=")) == 64
    int(mac.removeprefix("v1="), 16)


@pytest.mark.parametrize(
    ("age", "valid"),
    [
        (timedelta(seconds=59), True),
        (timedelta(seconds=61), False),
        (timedelta(seconds=-59), True),
        (timedelta(seconds=-61), False),
    ],
    ids=["59s-old", "61s-old", "59s-ahead", "61s-ahead"],
)
def test_signatures_are_valid_for_a_minute_either_way(
    clock: FrozenClock, secret: str, age: timedelta, valid: bool
) -> None:
    signature = sign_client_ip(IP, secret=secret, at=clock.now() - age)

    assert verify_client_ip(IP, signature, secret=secret, clock=clock) is valid


def test_signatures_are_checked_on_the_apps_clock_in_the_test_profile(clock: FrozenClock) -> None:
    assert client_ip_clock(AppProfile.TEST, clock) is clock


@pytest.mark.parametrize("profile", [AppProfile.DEV, AppProfile.DEMO, AppProfile.PROD])
def test_signatures_are_checked_in_real_time_in_every_other_profile(
    clock: FrozenClock, profile: AppProfile
) -> None:
    assert isinstance(client_ip_clock(profile, clock), SystemClock)


def test_on_a_frozen_stack_a_signature_from_the_web_apps_real_clock_verifies(
    clock: FrozenClock, secret: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The web app's server signs with the real time; the API's business time stands at the anchor.
    monkeypatch.setattr(SystemClock, "now", lambda _self: REAL_NOW)
    signature = sign_client_ip(IP, secret=secret, at=REAL_NOW - timedelta(seconds=5))

    assert verify_client_ip(
        IP, signature, secret=secret, clock=client_ip_clock(AppProfile.DEV, clock)
    )
    # Measured on the frozen clock instead, the same signature would be months old.
    assert not verify_client_ip(IP, signature, secret=secret, clock=clock)


def test_a_signature_for_another_ip_or_key_fails(clock: FrozenClock, secret: str) -> None:
    signature = sign_client_ip(IP, secret=secret, at=clock.now())

    assert not verify_client_ip("203.0.113.8", signature, secret=secret, clock=clock)
    assert not verify_client_ip(IP, signature, secret=secrets.token_urlsafe(48), clock=clock)


def test_a_tampered_mac_fails(clock: FrozenClock, secret: str) -> None:
    signature = sign_client_ip(IP, secret=secret, at=clock.now())
    flipped = "0" if signature[-1] != "0" else "1"

    assert not verify_client_ip(IP, signature[:-1] + flipped, secret=secret, clock=clock)


def test_a_signed_value_that_is_not_an_ip_address_fails(clock: FrozenClock, secret: str) -> None:
    signature = sign_client_ip("localhost", secret=secret, at=clock.now())

    assert not verify_client_ip("localhost", signature, secret=secret, clock=clock)


@pytest.mark.parametrize(
    "signature",
    [
        "",
        "garbage",
        "t=abc,v1=00",
        "v1=00",
        "t=1",
        "t=,v1=",
        "t=1;v1=00",
        # Too large for a float: the age check must not overflow.
        f"t={'9' * 400},v1=00",
        f"t=-{'9' * 400},v1=00",
    ],
)
def test_a_malformed_signature_fails(clock: FrozenClock, secret: str, signature: str) -> None:
    assert not verify_client_ip(IP, signature, secret=secret, clock=clock)
