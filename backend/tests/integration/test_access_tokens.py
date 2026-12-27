"""Personal access tokens through the API: created once, stored as a hash, limited and revoked.

Every token is made while the test runs. The row keeps the token's SHA-256 and its first 16
characters, never the rest; the creation's response is the only place the token appears. A person
holds at most ten active tokens, each with a name of its own; deactivation, an admin's "sign out
everywhere" and a password change revoke them all, and the expiry job ends the ones past their
day. A token is made only for a sign-in that has not ended, by a person whose role is still the
one their sign-in carries.
"""

import hashlib
import re
import secrets
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import LogCapture
from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.mcp import TOKENS, client, create_token, slug_of
from verve.core.clock import FrozenClock
from verve.core.security import PasswordHasher
from verve.jobs.schedules import expire_access_tokens
from verve.modules.identity import tokens_router
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.ops.users import set_user_password

FORMAT: Final = re.compile(r"^vrv_pat_[A-Za-z0-9_-]{43}$")
ROW: Final = "SELECT t::text FROM app.personal_access_tokens t WHERE id = %s"
STORED: Final = (
    "SELECT token_hash, prefix, scopes, expires_at, created_at, revoked_reason, last_used_at "
    "FROM app.personal_access_tokens WHERE id = %s"
)
REASONS: Final = "SELECT revoked_reason FROM app.personal_access_tokens WHERE user_id = %s"
TOKEN_COUNT: Final = "SELECT count(*) FROM app.personal_access_tokens WHERE user_id = %s"
NEW_PASSWORD: Final = "a brand new and long passphrase"

type As = Callable[[Persona], dict[str, str]]


def stored(company: Database, token_id: str) -> tuple[Any, ...]:
    (row,) = fetch_all(company.owner_url, STORED, (uuid.UUID(token_id),))
    return row


def reasons(company: Database, user_id: uuid.UUID) -> list[str | None]:
    return [reason for (reason,) in fetch_all(company.owner_url, REASONS, (user_id,))]


def tokens_of(company: Database, user_id: uuid.UUID) -> int:
    ((found,),) = fetch_all(company.owner_url, TOKEN_COUNT, (user_id,))
    number: int = found
    return number


async def signed_in(api: httpx.AsyncClient, persona: str) -> dict[str, Any]:
    """Sign in as a persona; return the session's tokens."""
    response = await api.post("/api/v1/auth/persona", json={"persona": persona})
    assert response.status_code == 200, response.text
    tokens: dict[str, Any] = response.json()
    return tokens


def user_of(company: Database, persona: Persona) -> tuple[uuid.UUID, int]:
    ((user_id, version),) = fetch_all(
        company.owner_url,
        "SELECT id, version FROM app.users WHERE email = %s",
        (PERSONA_EMAILS[persona],),
    )
    return user_id, version


async def test_a_token_is_shown_once_and_only_its_hash_and_prefix_are_stored(
    api: httpx.AsyncClient, as_: As, company: Database
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=["hr.read", "hr.write"])

    assert FORMAT.fullmatch(token)
    token_hash, prefix, scopes, expires_at, created_at, reason, used = stored(company, record["id"])
    assert bytes(token_hash) == hashlib.sha256(token.encode()).digest()
    assert len(bytes(token_hash)) == 32
    assert prefix == token[:16] == record["prefix"]
    assert scopes == ["hr.read", "hr.write"]
    assert expires_at - created_at == timedelta(days=30)
    assert (reason, used) == (None, None)
    ((row,),) = fetch_all(company.owner_url, ROW, (uuid.UUID(record["id"]),))
    assert token not in row
    assert token[16:] not in row
    assert record["state"] == "active"
    listed = await api.get(TOKENS, headers=as_(Persona.PRIYA))
    assert listed.status_code == 200, listed.text
    assert token not in listed.text
    assert token[16:] not in listed.text
    assert [item["id"] for item in listed.json()["items"]] == [record["id"]]


async def test_a_replayed_creation_returns_no_token(api: httpx.AsyncClient, as_: As) -> None:
    body = {"name": "Cursor", "scopes": ["hr.read"], "expires_in_days": 7}
    headers = as_(Persona.PRIYA) | {"Idempotency-Key": "first-token"}

    first = await api.post(TOKENS, json=body, headers=headers)
    again = await api.post(TOKENS, json=body, headers=headers)

    assert first.status_code == again.status_code == 201
    token = first.json()["token"]
    assert again.json()["token"] is None
    assert token not in again.text
    assert again.json()["access_token"]["id"] == first.json()["access_token"]["id"]


@pytest.mark.parametrize("days", [7, 90])
async def test_a_token_lasts_7_30_or_90_days(
    api: httpx.AsyncClient, as_: As, company: Database, days: int
) -> None:
    _, record = await create_token(api, as_(Persona.ARJUN), days=days)

    _, _, _, expires_at, created_at, _, _ = stored(company, record["id"])
    assert expires_at - created_at == timedelta(days=days)


@pytest.mark.parametrize("days", [0, 1, 14, 31, 365])
async def test_any_other_lifetime_is_refused(api: httpx.AsyncClient, as_: As, days: int) -> None:
    body = {"name": "VS Code", "scopes": ["hr.read"], "expires_in_days": days}

    response = await api.post(TOKENS, json=body, headers=as_(Persona.ARJUN))

    assert response.status_code == 422, response.text


async def test_an_eleventh_active_token_is_refused(
    api: httpx.AsyncClient, as_: As, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The creation limit (ten an hour) would answer first: this test is about active tokens.
    monkeypatch.setattr(tokens_router, "CREATE_LIMIT", 100)
    headers = as_(Persona.ARJUN)
    for number in range(10):
        await create_token(api, headers, name=f"Editor {number}")

    eleventh = await api.post(
        TOKENS, json={"name": "Editor 10", "scopes": ["hr.read"]}, headers=headers
    )

    assert eleventh.status_code == 409, eleventh.text
    assert slug_of(eleventh) == "token-limit"


async def test_more_than_ten_creations_an_hour_are_rate_limited(
    api: httpx.AsyncClient, as_: As
) -> None:
    headers = as_(Persona.ARJUN)
    records = [(await create_token(api, headers, name=f"Editor {n}"))[1] for n in range(10)]
    revoked = await api.delete(f"{TOKENS}/{records[0]['id']}", headers=headers)
    assert revoked.status_code == 204

    eleventh = await api.post(
        TOKENS, json={"name": "Editor 10", "scopes": ["hr.read"]}, headers=headers
    )

    assert eleventh.status_code == 429, eleventh.text
    assert "retry-after" in eleventh.headers


async def test_a_name_is_taken_while_its_token_is_not_revoked(
    api: httpx.AsyncClient, as_: As
) -> None:
    headers = as_(Persona.PRIYA)
    _, record = await create_token(api, headers, name="VS Code")

    same = await api.post(TOKENS, json={"name": "vs code", "scopes": ["hr.read"]}, headers=headers)
    assert same.status_code == 409, same.text
    assert slug_of(same) == "token-name-taken"
    # Another person may use the name.
    await create_token(api, as_(Persona.ARJUN), name="VS Code")

    revoked = await api.delete(f"{TOKENS}/{record['id']}", headers=headers)
    assert revoked.status_code == 204
    await create_token(api, headers, name="VS Code")


async def test_a_scope_the_role_cannot_use_is_refused(api: httpx.AsyncClient, as_: As) -> None:
    body = {"name": "Analytics", "scopes": ["hr.read", "analytics.read"]}

    priya = await api.post(TOKENS, json=body, headers=as_(Persona.PRIYA))
    arjun = await api.post(TOKENS, json=body, headers=as_(Persona.ARJUN))

    assert priya.status_code == 422, priya.text
    assert slug_of(priya) == "scope-not-available"
    assert arjun.status_code == 201, arjun.text


@pytest.mark.parametrize("scopes", [["hr.write"], [], ["hr.read", "admin.all"]])
async def test_scopes_must_be_known_and_writes_need_reads(
    api: httpx.AsyncClient, as_: As, scopes: list[str]
) -> None:
    response = await api.post(
        TOKENS, json={"name": "Editor", "scopes": scopes}, headers=as_(Persona.ARJUN)
    )

    assert response.status_code == 422, response.text


async def test_only_the_owner_revokes_a_token_and_revoking_twice_is_fine(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA))
    path = f"{TOKENS}/{record['id']}"

    someone_else = await api.delete(path, headers=as_(Persona.ARJUN))
    assert someone_else.status_code == 404, someone_else.text
    assert stored(company, record["id"])[5] is None

    first = await api.delete(path, headers=as_(Persona.PRIYA))
    second = await api.delete(path, headers=as_(Persona.PRIYA))
    assert (first.status_code, second.status_code) == (204, 204)
    assert stored(company, record["id"])[5] == "user"
    listed = await api.get(TOKENS, params={"state": "revoked"}, headers=as_(Persona.PRIYA))
    assert [item["id"] for item in listed.json()["items"]] == [record["id"]]
    async with client(company_app, token) as mcp:
        response = await mcp.raw("server/discover")
    assert response.status_code == 401


async def test_deactivation_revokes_every_active_token(
    api: httpx.AsyncClient, as_: As, company: Database
) -> None:
    headers = as_(Persona.PRIYA)
    await create_token(api, headers, name="One")
    await create_token(api, headers, name="Two")
    user_id, version = user_of(company, Persona.PRIYA)

    response = await api.patch(
        f"/api/v1/admin/users/{user_id}",
        json={"is_active": False},
        headers=as_(Persona.KABIR) | {"If-Match": f'"{version}"'},
    )

    assert response.status_code == 200, response.text
    assert reasons(company, user_id) == ["deactivated", "deactivated"]


async def test_signing_someone_out_everywhere_revokes_their_tokens(
    api: httpx.AsyncClient, as_: As, company: Database
) -> None:
    await create_token(api, as_(Persona.ARJUN))
    user_id, _ = user_of(company, Persona.ARJUN)

    response = await api.post(
        f"/api/v1/admin/users/{user_id}/revoke-sessions", headers=as_(Persona.KABIR)
    )

    assert response.status_code == 204, response.text
    assert reasons(company, user_id) == ["admin"]


async def test_a_password_change_revokes_every_token(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    await create_token(api, as_(Persona.MEERA))
    user_id, _ = user_of(company, Persona.MEERA)

    changed = await set_user_password(
        company.app_url,
        PERSONA_EMAILS[Persona.MEERA],
        secrets.token_urlsafe(18),
        clock=company_app.state.clock,
        ids=company_app.state.ids,
    )

    assert changed
    assert reasons(company, user_id) == ["password_change"]


async def test_a_new_password_set_through_the_api_ends_the_persons_access_tokens(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    # The production hashing cost has its own unit test; here it would only slow things down.
    company_app.state.password_hasher = PasswordHasher(
        time_cost=1, memory_cost_kib=8, parallelism=1
    )
    headers = as_(Persona.MEERA)
    token, record = await create_token(api, headers)
    user_id, _ = user_of(company, Persona.MEERA)

    changed = await api.post(
        "/api/v1/auth/password", json={"new_password": NEW_PASSWORD}, headers=headers
    )

    assert changed.status_code == 204, changed.text
    assert reasons(company, user_id) == ["password_change"]
    ((revoked_at,),) = fetch_all(
        company.owner_url,
        "SELECT revoked_at FROM app.personal_access_tokens WHERE id = %s",
        (uuid.UUID(record["id"]),),
    )
    assert revoked_at is not None
    async with client(company_app, token) as mcp:
        response = await mcp.raw("server/discover")
    assert response.status_code == 401


async def test_a_token_is_made_only_for_a_sign_in_that_has_not_ended(
    api: httpx.AsyncClient, company: Database
) -> None:
    session = await signed_in(api, "priya")
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    user_id = uuid.UUID(session["user"]["user_id"])
    await create_token(api, headers, name="Before")

    ended = await api.post("/api/v1/auth/logout", json={"refresh_token": session["refresh_token"]})
    assert ended.status_code == 204, ended.text
    # The access token itself is still within its 15 minutes.
    still = await api.get("/api/v1/auth/me", headers=headers)
    assert still.status_code == 200, still.text

    after = await api.post(TOKENS, json={"name": "After", "scopes": ["hr.read"]}, headers=headers)

    assert after.status_code == 401, after.text
    assert "www-authenticate" in after.headers
    assert tokens_of(company, user_id) == 1


async def test_a_token_is_not_made_for_a_role_the_person_no_longer_has(
    api: httpx.AsyncClient, as_: As, company: Database
) -> None:
    # Arjun's sign-in says manager; the database has made them an employee since.
    headers = as_(Persona.ARJUN)
    user_id, _ = user_of(company, Persona.ARJUN)
    fetch_all(
        company.owner_url,
        "UPDATE app.users SET role = 'employee' WHERE id = %s RETURNING id",
        (user_id,),
    )

    response = await api.post(
        TOKENS, json={"name": "VS Code", "scopes": ["hr.read"]}, headers=headers
    )

    assert response.status_code == 401, response.text
    assert tokens_of(company, user_id) == 0


async def test_last_use_is_recorded_at_most_once_a_minute(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA))
    clock: FrozenClock = company_app.state.clock

    async with client(company_app, token) as mcp:
        await mcp.discover()
        first = stored(company, record["id"])[6]
        await mcp.discover()
        second = stored(company, record["id"])[6]
        clock.advance(timedelta(minutes=1, seconds=1))
        await mcp.discover()
        third = stored(company, record["id"])[6]

    assert first is not None
    assert second == first
    assert third - first > timedelta(minutes=1)
    listed = await api.get(TOKENS, headers=as_(Persona.PRIYA))
    (item,) = listed.json()["items"]
    assert item["last_used_at"] is not None


async def test_the_expiry_job_ends_tokens_past_their_day_and_frees_their_names(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, jobs: Jobs
) -> None:
    headers = as_(Persona.PRIYA)
    token, short = await create_token(api, headers, name="Short", days=7)
    _, long = await create_token(api, headers, name="Long", days=90)
    now = company_app.state.clock.now()

    expired = await expire_access_tokens(jobs.deps, now + timedelta(days=8))

    assert expired == 1
    assert stored(company, short["id"])[5] == "expired"
    assert stored(company, long["id"])[5] is None
    ((audited,),) = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'access_token.expired' "
        "AND entity_id = %s",
        (uuid.UUID(short["id"]),),
    )
    assert audited == 1
    await create_token(api, headers, name="Short", days=7)
    async with client(company_app, token) as mcp:
        response = await mcp.raw("server/discover")
    assert response.status_code == 401


async def test_the_token_never_appears_in_the_logs(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI, logs: LogCapture
) -> None:
    token, record = await create_token(api, as_(Persona.ARJUN), scopes=["hr.read", "hr.write"])

    async with client(company_app, token) as mcp:
        await mcp.discover()
        await mcp.list_tools()
        await mcp.raw("no/such/method")
    await api.delete(f"{TOKENS}/{record['id']}", headers=as_(Persona.ARJUN))
    async with client(company_app, token) as mcp:
        await mcp.raw("server/discover")

    assert logs.events("access_token.created")
    assert logs.events("access_token.revoked")
    assert logs.events("mcp.request")
    assert token not in logs.text
    assert token[16:] not in logs.text
