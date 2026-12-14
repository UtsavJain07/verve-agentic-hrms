"""Sign-in, sessions and passwords through the API, on a copy of the seeded company."""

import asyncio
import random
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import AppRunner, SettingsMaker
from testkit.databases import Database, execute, fetch_all
from verve.core.clock import FrozenClock, SystemClock
from verve.core.config import AppProfile
from verve.core.ids import IdFactory
from verve.core.permissions import permissions_for
from verve.core.ratelimit import PERSONA_IP_LIMIT
from verve.core.security import PasswordHasher, Role, hash_refresh_token, sign_client_ip
from verve.main import create_app
from verve.ops.users import set_user_password

V: Final = "/api/v1"
PRIYA: Final = "priya.nair@example.com"
PASSWORD: Final = "correct horse battery staple"
NEW_PASSWORD: Final = "a brand new and long passphrase"
SIGNED_IP: Final = "203.0.113.9"
# The address httpx's in-process transport reports as the TCP peer.
PEER_IP: Final = "127.0.0.1"
# Token lifetimes in seconds.
FIFTEEN_MINUTES: Final = 15 * 60
WEEK: Final = 7 * 24 * 60 * 60
# The real time on a stack frozen at the anchor date: months later.
REAL_NOW: Final = datetime(2027, 6, 1, 4, 30, tzinfo=UTC)
DEACTIVATE_PRIYA: Final = (
    "UPDATE app.users SET is_active = false WHERE email = 'priya.nair@example.com'"
)


@pytest.fixture
def fast_hashing(company_app: FastAPI) -> None:
    # The production hashing cost has its own unit test; here it would only slow things down.
    company_app.state.password_hasher = PasswordHasher(
        time_cost=1, memory_cost_kib=8, parallelism=1
    )


def bearer_of(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def user_id_of(tokens: dict[str, Any]) -> uuid.UUID:
    return uuid.UUID(tokens["user"]["user_id"])


async def persona(api: httpx.AsyncClient, name: str, **kwargs: Any) -> dict[str, Any]:
    response = await api.post(f"{V}/auth/persona", json={"persona": name}, **kwargs)
    assert response.status_code == 200, response.text
    tokens: dict[str, Any] = response.json()
    return tokens


async def give_password(
    api: httpx.AsyncClient, name: str = "priya", password: str = PASSWORD
) -> dict[str, Any]:
    """Sign in as a persona and set their first password; return that session's tokens."""
    tokens = await persona(api, name)
    response = await api.post(
        f"{V}/auth/password", headers=bearer_of(tokens), json={"new_password": password}
    )
    assert response.status_code == 204, response.text
    return tokens


async def login(
    api: httpx.AsyncClient, email: str = PRIYA, password: str = PASSWORD, **kwargs: Any
) -> httpx.Response:
    return await api.post(f"{V}/auth/login", json={"email": email, "password": password}, **kwargs)


async def refresh(api: httpx.AsyncClient, token: str) -> httpx.Response:
    return await api.post(f"{V}/auth/refresh", json={"refresh_token": token})


def audit_rows(company: Database, action: str) -> list[tuple[Any, ...]]:
    return fetch_all(
        company.owner_url,
        "SELECT actor_user_id, entity_id, after FROM audit.audit_log WHERE action = %s "
        "ORDER BY seq",
        (action,),
    )


def token_rows(company: Database, user_id: uuid.UUID) -> list[tuple[Any, ...]]:
    """Each refresh token of the user: (family, parent, rotated?, revoked reason, ip)."""
    return fetch_all(
        company.owner_url,
        "SELECT family_id, parent_id, rotated_at IS NOT NULL, revoked_reason, host(ip) "
        "FROM app.refresh_tokens WHERE user_id = %s ORDER BY issued_at, id",
        (user_id,),
    )


def problem_type(response: httpx.Response) -> str:
    value: str = response.json()["type"]
    return value.removeprefix("urn:verve:problem:")


@pytest.mark.usefixtures("fast_hashing")
async def test_password_sign_in_starts_an_audited_session(
    api: httpx.AsyncClient, company: Database
) -> None:
    await give_password(api)

    response = await login(api, headers={"User-Agent": "Verve tests"})

    assert response.status_code == 200, response.text
    tokens = response.json()
    assert tokens["user"]["email"] == PRIYA
    assert tokens["user"]["role"] == "employee"
    assert tokens["access_expires_at"] == "2026-10-26T04:45:00.000Z"
    assert tokens["refresh_expires_at"].startswith("2026-11-02T04:30:00.")
    # The same expiries as lifetimes, which the web app counts from its own clock.
    assert (tokens["access_expires_in"], tokens["refresh_expires_in"]) == (FIFTEEN_MINUTES, WEEK)
    me = await api.get(f"{V}/auth/me", headers=bearer_of(tokens))
    assert me.json()["email"] == PRIYA
    user_id = user_id_of(tokens)
    *_, newest = token_rows(company, user_id)
    assert newest[3:] == (None, PEER_IP)
    logins = audit_rows(company, "auth.login")
    ((actor, entity, _),) = [row for row in logins if row[2] == {"method": "password"}]
    assert actor == entity == user_id
    ((last_login, agent),) = fetch_all(
        company.owner_url,
        "SELECT u.last_login_at IS NOT NULL, t.user_agent FROM app.users u "
        "JOIN app.refresh_tokens t ON t.user_id = u.id WHERE u.id = %s "
        "ORDER BY t.issued_at DESC LIMIT 1",
        (user_id,),
    )
    assert last_login
    assert agent == "Verve tests"


@pytest.mark.usefixtures("fast_hashing")
async def test_the_email_is_matched_without_case_or_spaces(api: httpx.AsyncClient) -> None:
    await give_password(api)

    response = await login(api, email="  Priya.Nair@Example.COM ")

    assert response.status_code == 200, response.text


@pytest.mark.usefixtures("fast_hashing")
async def test_a_wrong_password_and_an_unknown_email_get_the_same_answer(
    api: httpx.AsyncClient, company: Database
) -> None:
    await give_password(api)

    wrong_password = await login(api, password="not the right passphrase")
    unknown_email = await login(api, email="nobody@example.com")

    for response in (wrong_password, unknown_email):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert problem_type(response) == "invalid-credentials"
    keys = ("type", "title", "status", "detail")
    assert [wrong_password.json()[key] for key in keys] == [
        unknown_email.json()[key] for key in keys
    ]
    # Only the known account's failure can name a user.
    ((actor, entity, after),) = audit_rows(company, "auth.login_failed")
    assert actor == entity
    assert after is None


async def test_a_user_without_a_password_cannot_sign_in_with_one(api: httpx.AsyncClient) -> None:
    response = await login(api, password="any passphrase at all")

    assert response.status_code == 401
    assert problem_type(response) == "invalid-credentials"


@pytest.mark.usefixtures("fast_hashing")
async def test_an_ip_gets_five_sign_in_attempts_a_minute(
    api: httpx.AsyncClient, company_app: FastAPI
) -> None:
    await give_password(api)
    for _ in range(5):
        assert (await login(api, password="not the right passphrase")).status_code == 401

    # Even the right password waits for the next minute.
    limited = await login(api)
    company_app.state.clock.advance(timedelta(minutes=1))
    allowed = await login(api)

    assert limited.status_code == 429
    assert problem_type(limited) == "rate-limited"
    assert 1 <= int(limited.headers["Retry-After"]) <= 60
    assert allowed.status_code == 200, allowed.text


@pytest.mark.usefixtures("fast_hashing")
async def test_an_account_locks_after_ten_failures_in_an_hour(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    clock = company_app.state.clock
    await give_password(api)

    # Five a minute is all one IP may try, so the failures are spread over two minutes.
    for attempt in range(10):
        if attempt == 5:
            clock.advance(timedelta(minutes=1))
        if attempt == 9:
            clock.advance(timedelta(seconds=50))
        assert (await login(api, password="not the right passphrase")).status_code == 401
    clock.advance(timedelta(seconds=15))
    locked = await login(api)
    clock.advance(timedelta(minutes=1))
    unlocked = await login(api)

    assert locked.status_code == 429
    assert problem_type(locked) == "rate-limited"
    assert "for this account" in locked.json()["detail"]
    assert 1 <= int(locked.headers["Retry-After"]) <= 60
    assert unlocked.status_code == 200, unlocked.text
    assert len(audit_rows(company, "auth.login_failed")) == 10


async def test_each_persona_signs_in_without_a_password(
    api: httpx.AsyncClient, company: Database
) -> None:
    roles = {}
    for name in ("priya", "arjun", "meera", "rohan", "kabir"):
        tokens = await persona(api, name)
        roles[name] = tokens["user"]["role"]

    assert roles == {
        "priya": "employee",
        "arjun": "manager",
        "meera": "hr",
        "rohan": "hr",
        "kabir": "admin",
    }
    methods = [after for _, _, after in audit_rows(company, "auth.login")]
    assert {"method": "persona", "persona": "kabir"} in methods


async def test_parallel_sign_ins_as_one_person_each_start_a_session(
    api: httpx.AsyncClient,
) -> None:
    # Demo visitors often pick the same person at the same moment.
    responses = await asyncio.gather(
        *(api.post(f"{V}/auth/persona", json={"persona": "meera"}) for _ in range(5))
    )

    assert [response.status_code for response in responses] == [200] * 5
    assert len({response.json()["refresh_token"] for response in responses}) == 5


async def test_a_stack_frozen_at_the_anchor_limits_sign_ins_by_real_minutes(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    company: Database,
    anchor: date,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A dev stack replaying recordings runs on a clock frozen at the anchor date (given directly
    # here), and a browser journey on it signs in again and again over real minutes. The frozen
    # clock moves a millisecond a reading, so the limits count real time instead.
    real = {"now": REAL_NOW}
    monkeypatch.setattr(SystemClock, "now", lambda _self: real["now"])
    app = create_app(
        make_settings(app_profile=AppProfile.DEV, database_url=company.app_url),
        clock=FrozenClock(anchor),
    )
    async with run_app(app) as client:
        within_a_minute = [
            (await client.post(f"{V}/auth/persona", json={"persona": "priya"})).status_code
            for _ in range(PERSONA_IP_LIMIT + 1)
        ]
        real["now"] += timedelta(minutes=1)
        a_minute_later = await persona(client, "priya")

    assert within_a_minute == [200] * PERSONA_IP_LIMIT + [429]
    # Business time is still the anchor date.
    assert a_minute_later["access_expires_at"].startswith(f"{anchor.isoformat()}T")


async def test_signing_in_records_the_time_but_is_not_an_edit(
    api: httpx.AsyncClient, company: Database
) -> None:
    query = "SELECT version, last_login_at FROM app.users WHERE id = %s"
    user_id = user_id_of(await persona(api, "meera"))
    [(version, first_login)] = fetch_all(company.owner_url, query, (user_id,))

    await persona(api, "meera")

    [(version_after, last_login)] = fetch_all(company.owner_url, query, (user_id,))
    # An admin who loaded this user before the sign-in can still save with that version.
    assert version_after == version
    assert last_login > first_login


@pytest.mark.usefixtures("fast_hashing")
async def test_parallel_sign_ins_that_upgrade_the_hash_all_succeed(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    await give_password(api)
    # New cost settings: each sign-in verifies the old hash and stores a new one.
    company_app.state.password_hasher = PasswordHasher(
        time_cost=2, memory_cost_kib=8, parallelism=1
    )

    responses = await asyncio.gather(*(login(api) for _ in range(4)))

    assert [response.status_code for response in responses] == [200] * 4
    [(stored,)] = fetch_all(
        company.owner_url, "SELECT password_hash FROM app.users WHERE email = %s", (PRIYA,)
    )
    assert ",t=2," in stored


async def test_the_role_picker_lists_the_personas_in_order(api: httpx.AsyncClient) -> None:
    response = await api.get(f"{V}/auth/personas")

    assert response.status_code == 200, response.text
    cards = response.json()
    assert [
        (card["persona"], card["name"], card["title"], card["role"], card["department"])
        for card in cards
    ] == [
        ("priya", "Priya Nair", "Software Engineer", "employee", "Engineering"),
        ("arjun", "Arjun Mehta", "Engineering Manager", "manager", "Engineering"),
        ("meera", "Meera Iyer", "HR Business Partner", "hr", "People Ops"),
        ("rohan", "Rohan Kulkarni", "HR Operations Specialist", "hr", "People Ops"),
        ("kabir", "Kabir Shah", "Platform Admin", "admin", "Operations"),
    ]
    assert all(card["tile_color"].startswith("#") for card in cards)


async def test_an_unknown_persona_is_refused(api: httpx.AsyncClient) -> None:
    response = await api.post(f"{V}/auth/persona", json={"persona": "mallory"})

    assert response.status_code == 422


async def test_a_deactivated_persona_is_neither_listed_nor_signed_in(
    api: httpx.AsyncClient, company: Database
) -> None:
    execute(company.owner_url, DEACTIVATE_PRIYA)

    cards = (await api.get(f"{V}/auth/personas")).json()
    response = await api.post(f"{V}/auth/persona", json={"persona": "priya"})

    assert [card["persona"] for card in cards] == ["arjun", "meera", "rohan", "kabir"]
    assert response.status_code == 404
    assert "not available" in response.json()["detail"]


@asynccontextmanager
async def api_with(
    make_settings: SettingsMaker, run_app: AppRunner, company: Database, **values: Any
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    app = create_app(make_settings(database_url=company.app_url, **values))
    async with run_app(app) as client:
        yield app, client


async def test_personas_are_off_in_prod(
    make_settings: SettingsMaker, run_app: AppRunner, company: Database
) -> None:
    async with api_with(
        make_settings,
        run_app,
        company,
        app_profile=AppProfile.PROD,
        jwt_secret=secrets.token_urlsafe(48),
    ) as (_, client):
        cards = await client.get(f"{V}/auth/personas")
        sign_in = await client.post(f"{V}/auth/persona", json={"persona": "kabir"})

    assert cards.status_code == 404
    assert sign_in.status_code == 404
    assert sign_in.json()["detail"] == "Demo personas are not available here."


async def test_personas_work_in_the_demo(
    make_settings: SettingsMaker, run_app: AppRunner, company: Database
) -> None:
    async with api_with(
        make_settings,
        run_app,
        company,
        app_profile=AppProfile.DEMO,
        jwt_secret=secrets.token_urlsafe(48),
    ) as (_, client):
        response = await client.post(f"{V}/auth/persona", json={"persona": "kabir"})

    assert response.status_code == 200, response.text
    assert response.json()["user"]["role"] == "admin"


async def test_a_refresh_rotates_the_token_within_its_session(
    api: httpx.AsyncClient, company: Database
) -> None:
    first = await persona(api, "priya")

    response = await refresh(api, first["refresh_token"])

    assert response.status_code == 200, response.text
    second = response.json()
    assert second["refresh_token"] != first["refresh_token"]
    assert second["access_token"] != first["access_token"]
    assert (await api.get(f"{V}/auth/me", headers=bearer_of(second))).status_code == 200
    (old, new) = token_rows(company, user_id_of(first))
    assert old[0] == new[0]
    assert old[2:4] == (True, None)
    assert new[2:4] == (False, None)
    assert new[1] is not None


async def test_a_repeat_within_30_seconds_gets_the_same_successor(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    first = await persona(api, "priya")
    rotated = (await refresh(api, first["refresh_token"])).json()

    company_app.state.clock.advance(timedelta(seconds=29))
    repeated = await refresh(api, first["refresh_token"])

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["refresh_token"] == rotated["refresh_token"]
    assert len(token_rows(company, user_id_of(first))) == 2
    # A new access token, with its whole lifetime; the same successor is 29 seconds older (and a
    # few of the frozen clock's milliseconds), so it has 30 whole seconds less left.
    assert rotated["refresh_expires_in"] == WEEK
    assert repeated.json()["access_expires_in"] == FIFTEEN_MINUTES
    assert repeated.json()["refresh_expires_in"] == WEEK - 30


async def test_a_token_reused_after_the_grace_window_ends_the_whole_session(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    first = await persona(api, "priya")
    other_session = await persona(api, "priya")
    rotated = (await refresh(api, first["refresh_token"])).json()

    company_app.state.clock.advance(timedelta(seconds=31))
    reused = await refresh(api, first["refresh_token"])
    successor = await refresh(api, rotated["refresh_token"])

    assert reused.status_code == 401
    assert problem_type(reused) == "invalid-refresh-token"
    assert successor.status_code == 401
    user_id = user_id_of(first)
    rows = token_rows(company, user_id)
    first_family = rows[0][0]
    revoked = {(family == first_family, reason) for family, _, _, reason, _ in rows}
    assert revoked == {(True, "reuse"), (False, None)}
    # The audit row was committed although the request failed.
    ((actor, entity, after),) = audit_rows(company, "auth.refresh_reused")
    assert actor is None
    assert entity == user_id
    assert after == {"family_id": str(first_family)}
    # Other sessions of the same user are untouched.
    assert (await refresh(api, other_session["refresh_token"])).status_code == 200


async def test_parallel_refreshes_rotate_once_and_revoke_nothing(
    api: httpx.AsyncClient, company: Database
) -> None:
    first = await persona(api, "priya")

    responses = await asyncio.gather(*(refresh(api, first["refresh_token"]) for _ in range(10)))

    assert [response.status_code for response in responses] == [200] * 10
    assert len({response.json()["refresh_token"] for response in responses}) == 1
    rows = token_rows(company, user_id_of(first))
    assert len(rows) == 2
    assert [reason for *_, reason, _ in rows] == [None, None]
    assert not audit_rows(company, "auth.refresh_reused")


def revoke_in_database(company: Database, token: str, reason: str) -> None:
    """Revoke one refresh token directly, as a revocation that missed its successor leaves it."""
    fetch_all(
        company.owner_url,
        "UPDATE app.refresh_tokens SET revoked_at = now(), revoked_reason = %s "
        "WHERE token_hash = %s RETURNING id",
        (reason, hash_refresh_token(token)),
    )


async def test_a_successor_issued_during_a_revocation_cannot_keep_the_session(
    api: httpx.AsyncClient, company: Database
) -> None:
    # A sign-out that ran while this token rotated revoked the old token, but its snapshot was
    # taken before the successor existed.
    first = await persona(api, "priya")
    second = (await refresh(api, first["refresh_token"])).json()
    revoke_in_database(company, first["refresh_token"], "logout")

    response = await refresh(api, second["refresh_token"])

    assert response.status_code == 401
    assert problem_type(response) == "invalid-refresh-token"
    assert [row[3] for row in token_rows(company, user_id_of(first))] == ["logout", "logout"]
    assert not audit_rows(company, "auth.refresh_reused")


async def test_a_repeat_within_the_grace_window_cannot_keep_a_revoked_session(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    first = await persona(api, "priya")
    second = (await refresh(api, first["refresh_token"])).json()
    third = (await refresh(api, second["refresh_token"])).json()
    revoke_in_database(company, first["refresh_token"], "admin")

    company_app.state.clock.advance(timedelta(seconds=10))
    repeated = await refresh(api, second["refresh_token"])
    latest = await refresh(api, third["refresh_token"])

    assert (repeated.status_code, latest.status_code) == (401, 401)
    assert [row[3] for row in token_rows(company, user_id_of(first))] == ["admin"] * 3


async def test_a_repeat_within_the_grace_window_is_refused_once_the_user_is_deactivated(
    api: httpx.AsyncClient, company: Database
) -> None:
    first = await persona(api, "priya")
    assert (await refresh(api, first["refresh_token"])).status_code == 200
    execute(company.owner_url, DEACTIVATE_PRIYA)

    repeated = await refresh(api, first["refresh_token"])

    assert repeated.status_code == 401


async def test_an_expired_refresh_token_is_refused(
    api: httpx.AsyncClient, company_app: FastAPI
) -> None:
    tokens = await persona(api, "priya")

    company_app.state.clock.advance(timedelta(days=7))
    response = await refresh(api, tokens["refresh_token"])

    assert response.status_code == 401
    assert problem_type(response) == "invalid-refresh-token"


@pytest.mark.parametrize(("token", "status"), [("x" * 43, 401), ("", 422), ("x" * 257, 422)])
async def test_unknown_and_malformed_refresh_tokens_are_refused(
    api: httpx.AsyncClient, token: str, status: int
) -> None:
    assert (await refresh(api, token)).status_code == status


async def test_signing_out_ends_the_session(api: httpx.AsyncClient, company: Database) -> None:
    tokens = await persona(api, "priya")

    first = await api.post(f"{V}/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    again = await api.post(f"{V}/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    unknown = await api.post(f"{V}/auth/logout", json={"refresh_token": "x" * 43})

    assert (first.status_code, again.status_code, unknown.status_code) == (204, 204, 204)
    assert (await refresh(api, tokens["refresh_token"])).status_code == 401
    assert [row[3] for row in token_rows(company, user_id_of(tokens))] == ["logout"]
    ((actor, entity, _),) = audit_rows(company, "auth.logout")
    assert actor == entity == user_id_of(tokens)


async def test_me_describes_the_signed_in_user(api: httpx.AsyncClient) -> None:
    tokens = await persona(api, "arjun")

    response = await api.get(f"{V}/auth/me", headers=bearer_of(tokens))

    assert response.status_code == 200, response.text
    me = response.json()
    assert me["email"] == "arjun.mehta@example.com"
    assert me["role"] == "manager"
    assert me["employee"]["name"] == "Arjun Mehta"
    assert me["permissions"] == sorted(permissions_for(Role.MANAGER))


@pytest.mark.parametrize(
    ("headers", "challenge"),
    [
        ({}, "Bearer"),
        ({"Authorization": "Bearer not-a-token"}, 'Bearer error="invalid_token"'),
        ({"Authorization": "Basic cHJpeWE6cGFzcw=="}, "Bearer"),
    ],
    ids=["missing", "invalid", "other-scheme"],
)
async def test_me_needs_a_valid_access_token(
    api: httpx.AsyncClient, headers: dict[str, str], challenge: str
) -> None:
    response = await api.get(f"{V}/auth/me", headers=headers)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == challenge


async def test_me_refuses_a_deactivated_user(api: httpx.AsyncClient, company: Database) -> None:
    tokens = await persona(api, "priya")
    execute(company.owner_url, DEACTIVATE_PRIYA)

    response = await api.get(f"{V}/auth/me", headers=bearer_of(tokens))

    assert response.status_code == 401


@pytest.mark.usefixtures("fast_hashing")
async def test_changing_a_password_needs_the_current_one(
    api: httpx.AsyncClient, company: Database
) -> None:
    tokens = await give_password(api)
    change = f"{V}/auth/password"

    missing = await api.post(change, headers=bearer_of(tokens), json={"new_password": NEW_PASSWORD})
    wrong = await api.post(
        change,
        headers=bearer_of(tokens),
        json={"current_password": "not the right passphrase", "new_password": NEW_PASSWORD},
    )
    right = await api.post(
        change,
        headers=bearer_of(tokens),
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )

    assert missing.status_code == 422
    assert missing.json()["errors"] == [
        {"pointer": "/body/current_password", "detail": "Field required"}
    ]
    assert wrong.status_code == 422
    assert wrong.json()["errors"][0]["detail"] == "Incorrect password"
    assert right.status_code == 204, right.text
    assert (await login(api, password=PASSWORD)).status_code == 401
    assert (await login(api, password=NEW_PASSWORD)).status_code == 200
    assert len(audit_rows(company, "user.password_changed")) == 2


@pytest.mark.parametrize("length", [14, 129])
async def test_a_new_password_must_be_15_to_128_characters(
    api: httpx.AsyncClient, length: int
) -> None:
    tokens = await persona(api, "priya")

    response = await api.post(
        f"{V}/auth/password", headers=bearer_of(tokens), json={"new_password": "p" * length}
    )

    assert response.status_code == 422


@pytest.mark.usefixtures("fast_hashing")
async def test_wrong_current_passwords_count_toward_the_lockout(
    api: httpx.AsyncClient, company_app: FastAPI
) -> None:
    tokens = await give_password(api)
    change = {"current_password": "not the right passphrase", "new_password": NEW_PASSWORD}
    for _ in range(10):
        response = await api.post(f"{V}/auth/password", headers=bearer_of(tokens), json=change)
        assert response.status_code == 422

    locked = await api.post(
        f"{V}/auth/password",
        headers=bearer_of(tokens),
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    company_app.state.clock.advance(timedelta(minutes=1))
    sign_in = await login(api)

    assert locked.status_code == 429
    assert sign_in.status_code == 200, sign_in.text


@pytest.mark.usefixtures("fast_hashing")
async def test_a_password_change_keeps_this_session_and_ends_the_others(
    api: httpx.AsyncClient, company: Database
) -> None:
    this = await persona(api, "priya")
    other = await persona(api, "priya")

    response = await api.post(
        f"{V}/auth/password", headers=bearer_of(this), json={"new_password": NEW_PASSWORD}
    )

    assert response.status_code == 204, response.text
    assert (await refresh(api, this["refresh_token"])).status_code == 200
    assert (await refresh(api, other["refresh_token"])).status_code == 401
    reasons = {row[0]: row[3] for row in token_rows(company, user_id_of(this))}
    assert set(reasons.values()) == {None, "password_change"}
    ((_, entity, _),) = audit_rows(company, "user.password_changed")
    assert entity == user_id_of(this)


async def test_a_hash_made_with_older_parameters_is_upgraded_at_sign_in(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    company_app.state.password_hasher = PasswordHasher(
        time_cost=1, memory_cost_kib=8, parallelism=1
    )
    tokens = await give_password(api)
    company_app.state.password_hasher = PasswordHasher(
        time_cost=2, memory_cost_kib=8, parallelism=1
    )

    response = await login(api)

    assert response.status_code == 200, response.text
    ((stored,),) = fetch_all(
        company.owner_url,
        "SELECT password_hash FROM app.users WHERE id = %s",
        (user_id_of(tokens),),
    )
    assert stored.startswith("$argon2id$v=19$m=8,t=2,p=1$")


async def test_a_deactivated_user_cannot_change_their_password(
    api: httpx.AsyncClient, company: Database
) -> None:
    tokens = await persona(api, "priya")
    execute(company.owner_url, DEACTIVATE_PRIYA)

    response = await api.post(
        f"{V}/auth/password", headers=bearer_of(tokens), json={"new_password": NEW_PASSWORD}
    )

    assert response.status_code == 401


@pytest.mark.usefixtures("fast_hashing")
async def test_a_deactivated_user_cannot_sign_in_or_refresh(
    api: httpx.AsyncClient, company: Database
) -> None:
    await give_password(api)
    tokens = (await login(api)).json()
    # Deactivated directly in the database, so no session was revoked: the checks must hold.
    execute(company.owner_url, DEACTIVATE_PRIYA)

    refreshed = await refresh(api, tokens["refresh_token"])
    signed_in = await login(api)

    assert refreshed.status_code == 401
    assert signed_in.status_code == 401
    assert problem_type(signed_in) == "invalid-credentials"


@pytest.mark.usefixtures("fast_hashing")
async def test_a_password_set_from_the_command_line_ends_every_session(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    tokens = await persona(api, "priya")
    clock = company_app.state.clock
    ids = IdFactory(clock, random.Random(1), "cli")

    found = await set_user_password(company.owner_url, PRIYA, PASSWORD, clock=clock, ids=ids)
    unknown = await set_user_password(
        company.owner_url, "nobody@example.com", PASSWORD, clock=clock, ids=ids
    )

    assert (found, unknown) == (True, False)
    assert (await refresh(api, tokens["refresh_token"])).status_code == 401
    assert [row[3] for row in token_rows(company, user_id_of(tokens))] == ["password_change"]
    assert (await login(api)).status_code == 200
    ((actor, entity, _),) = audit_rows(company, "user.password_set")
    assert actor is None
    assert entity == user_id_of(tokens)


async def test_the_user_agent_is_kept_short(api: httpx.AsyncClient, company: Database) -> None:
    tokens = await persona(api, "priya", headers={"User-Agent": "A" * 600})

    ((agent,),) = fetch_all(
        company.owner_url,
        "SELECT user_agent FROM app.refresh_tokens WHERE user_id = %s",
        (user_id_of(tokens),),
    )

    assert agent == "A" * 500


async def test_a_peer_address_that_is_not_an_ip_is_not_stored(
    company_app: FastAPI, company: Database
) -> None:
    # Some proxies and test servers report a name rather than an address.
    transport = httpx.ASGITransport(app=company_app, client=("proxy.internal", 50000))
    async with (
        company_app.router.lifespan_context(company_app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        tokens = await persona(client, "priya")

    assert token_rows(company, user_id_of(tokens))[-1][4] is None


BFF_KEY: Final = secrets.token_urlsafe(48)


def client_ip_headers(app: FastAPI, ip: str, key: str = BFF_KEY) -> dict[str, str]:
    signature = sign_client_ip(ip, secret=key, at=app.state.clock.now())
    return {"X-Verve-Client-IP": ip, "X-Verve-Client-IP-Signature": signature}


@pytest.mark.parametrize(
    ("signing_key", "stored_ip"),
    [(BFF_KEY, SIGNED_IP), (secrets.token_urlsafe(48), PEER_IP)],
    ids=["valid-signature", "wrong-key"],
)
async def test_the_signed_client_ip_is_trusted_only_with_a_valid_signature(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    company: Database,
    anchor: date,
    signing_key: str,
    stored_ip: str,
) -> None:
    async with api_with(
        make_settings,
        run_app,
        company,
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        bff_shared_secret=BFF_KEY,
    ) as (app, client):
        tokens = await persona(
            client, "priya", headers=client_ip_headers(app, SIGNED_IP, signing_key)
        )

    assert token_rows(company, user_id_of(tokens))[-1][4] == stored_ip


async def test_the_client_ip_header_is_ignored_without_a_shared_key(
    api: httpx.AsyncClient, company_app: FastAPI, company: Database
) -> None:
    tokens = await persona(api, "priya", headers=client_ip_headers(company_app, SIGNED_IP))

    assert token_rows(company, user_id_of(tokens))[-1][4] == PEER_IP


async def test_each_signed_client_ip_has_its_own_sign_in_limit(
    make_settings: SettingsMaker, run_app: AppRunner, company: Database, anchor: date
) -> None:
    async with api_with(
        make_settings,
        run_app,
        company,
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        bff_shared_secret=BFF_KEY,
    ) as (app, client):
        first = [await login(client, headers=client_ip_headers(app, SIGNED_IP)) for _ in range(6)]
        other = await login(client, headers=client_ip_headers(app, "203.0.113.10"))

    assert [response.status_code for response in first] == [401] * 5 + [429]
    assert other.status_code == 401
