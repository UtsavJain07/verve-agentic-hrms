"""Load-test tokens: sign-in tokens the API accepts, and `load-<n>` personal access tokens.

`verve load tokens` mints 15-minute sign-in tokens for the personas and the people in today's
headcount, and ten `hr.read` tokens spread over at least five managers, HR people or admins, at
most two each. Earlier `load-<n>` tokens are revoked first, each by its holder, and both the
creations and the revocations are audited; a person's other tokens are never touched.
"""

import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, fetch_all
from testkit.mcp import client, create_token, post
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.identity.token_errors import TokenLimit
from verve.ops import load_tokens
from verve.ops.load_tokens import mint_load_tokens, revoke_load_tokens

type As = Callable[[Persona], dict[str, str]]
type Sessions = async_sessionmaker[AsyncSession]

TTL: Final = timedelta(minutes=15)
DISCOVER: Final = "server/discover"
HOLDER_ROLES: Final = {"manager", "hr", "admin"}
# The people in the headcount on a day who can sign in, by employee code, and whether anyone in
# that headcount reports to them.
HEADCOUNT: Final = (
    "SELECT e.code, EXISTS (SELECT 1 FROM app.employees r WHERE r.manager_id = e.id "
    "AND r.join_date <= %s AND (r.exit_date IS NULL OR r.exit_date > %s)) "
    "FROM app.users u JOIN app.employees e ON e.id = u.employee_id "
    "WHERE u.is_active AND e.join_date <= %s AND (e.exit_date IS NULL OR e.exit_date > %s) "
    "ORDER BY e.code"
)
ACTIVE_LOAD_TOKENS: Final = (
    "SELECT count(*) FROM app.personal_access_tokens "
    "WHERE revoked_at IS NULL AND lower(name) ~ '^load-[0-9]+$'"
)
AUDITED: Final = (
    "SELECT action, actor_user_id, channel, count(*) FROM audit.audit_log "
    "WHERE entity_type = 'access_token' AND entity_id = ANY(%s) GROUP BY 1, 2, 3"
)


@pytest.fixture
async def sessions(company: Database, company_app: FastAPI) -> AsyncIterator[Sessions]:
    engine = make_engine(company.app_url)
    clock = company_app.state.clock
    yield make_session_factory(engine, clock=clock, ids=IdFactory(clock, None, "test"))
    await engine.dispose()


async def mint(
    sessions: Sessions, app: FastAPI, *, employees: int = 5, pats: int = 10
) -> dict[str, Any]:
    """Revoke earlier load-test tokens and mint new ones, as the command does."""
    clock = app.state.clock
    await revoke_load_tokens(sessions)
    minted = await mint_load_tokens(
        sessions,
        clock=clock,
        ids=IdFactory(clock, None, "load"),
        secret=app.state.jwt_secret.get_secret_value(),
        ttl=TTL,
        personas=True,
        employees=employees,
        pats=pats,
    )
    return minted.document


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_the_minted_sign_in_tokens_are_accepted_by_the_api(
    api: httpx.AsyncClient, company_app: FastAPI, sessions: Sessions
) -> None:
    document = await mint(sessions, company_app)

    assert document["version"] == 1
    issued, expires = (datetime.fromisoformat(document[key]) for key in ("issued_at", "expires_at"))
    assert expires - issued <= TTL
    assert expires - issued > TTL - timedelta(seconds=1)
    assert list(document["personas"]) == [persona.value for persona in PERSONA_EMAILS]
    for persona, email in PERSONA_EMAILS.items():
        me = await api.get(
            "/api/v1/auth/me", headers=bearer(document["personas"][persona]["token"])
        )
        assert me.status_code == 200, me.text
        assert me.json()["email"] == email
        assert me.json()["role"] == document["personas"][persona]["role"]
    assert len(document["employees"]) == 5
    for person in document["employees"]:
        me = await api.get("/api/v1/auth/me", headers=bearer(person["token"]))
        assert me.status_code == 200, me.text
        assert me.json()["user_id"] == person["user_id"]


async def test_the_employees_are_todays_headcount_by_code(
    company: Database, company_app: FastAPI, sessions: Sessions
) -> None:
    today = company_app.state.clock.today()
    expected = fetch_all(company.owner_url, HEADCOUNT, (today,) * 4)

    document = await mint(sessions, company_app, employees=10_000, pats=0)

    got = [(person["code"], person["is_manager"]) for person in document["employees"]]
    assert got == [(code, manager) for code, manager in expected]
    assert any(manager for _, manager in got)
    assert document["pats"] == []


@pytest.mark.usefixtures("api")
async def test_ten_hr_read_tokens_spread_over_five_holders_at_most_two_each(
    company: Database, company_app: FastAPI, sessions: Sessions
) -> None:
    document = await mint(sessions, company_app)

    tokens = document["pats"]
    assert [token["name"] for token in tokens] == [f"load-{n}" for n in range(1, 11)]
    holders = Counter(token["user_id"] for token in tokens)
    assert len(holders) == 5
    assert set(holders.values()) == {2}
    assert {token["role"] for token in tokens} <= HOLDER_ROLES
    assert len({token["role"] for token in tokens}) > 1
    personas = {person["user_id"] for person in document["personas"].values()}
    assert not personas & set(holders)
    assert {tuple(token["scopes"]) for token in tokens} == {("hr.read",)}
    for token in tokens[:5]:
        async with client(company_app, token["token"]) as mcp:
            names = {tool.name for tool in (await mcp.list_tools()).tools}
        assert "team_calendar" in names
    ids = [uuid.UUID(token["token_id"]) for token in tokens]
    audited = fetch_all(company.owner_url, AUDITED, (ids,))
    assert {(action, str(actor), channel) for action, actor, channel, _ in audited} == {
        ("access_token.created", user_id, "ui") for user_id in holders
    }
    assert sum(count for *_, count in audited) == 10


async def test_earlier_load_tokens_are_revoked_first_and_other_tokens_are_kept(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, sessions: Sessions
) -> None:
    own, _ = await create_token(api, as_(Persona.PRIYA), name="load-balancer")
    first = await mint(sessions, company_app)

    second = await mint(sessions, company_app)

    assert (await post(api, first["pats"][0]["token"], DISCOVER)).status_code == 401
    assert (await post(api, second["pats"][0]["token"], DISCOVER)).status_code == 200
    assert (await post(api, own, DISCOVER)).status_code == 200
    ids = [uuid.UUID(token["token_id"]) for token in first["pats"]]
    actions: Counter[str] = Counter()
    for action, _, channel, count in fetch_all(company.owner_url, AUDITED, (ids,)):
        assert channel == "ui"
        actions[action] += count
    assert actions == {"access_token.created": 10, "access_token.revoked": 10}
    assert await revoke_load_tokens(sessions) == 10
    assert await revoke_load_tokens(sessions) == 0
    assert (await post(api, own, DISCOVER)).status_code == 200


async def test_a_failed_creation_revokes_the_tokens_already_made(
    api: httpx.AsyncClient,
    company: Database,
    company_app: FastAPI,
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[str] = []
    real = load_tokens.create_token

    async def create(*args: Any, **kwargs: Any) -> Any:
        if len(made) == 3:
            raise TokenLimit("You already have 10 active tokens.")
        created = await real(*args, **kwargs)
        made.append(created.token)
        return created

    monkeypatch.setattr(load_tokens, "create_token", create)

    with pytest.raises(TokenLimit):
        await mint(sessions, company_app)

    assert fetch_all(company.owner_url, ACTIVE_LOAD_TOKENS) == [(0,)]
    assert len(made) == 3
    for token in made:
        assert (await post(api, token, DISCOVER)).status_code == 401
