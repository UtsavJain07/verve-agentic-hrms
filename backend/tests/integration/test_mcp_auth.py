"""Who may call `/mcp`, and how often: the bearer token, the 401 challenge and the rate limits.

A missing, malformed, unknown, revoked or expired token, or one whose person was deactivated, gets
401 with a challenge naming the protected resource metadata; a token in the query string counts
for nothing. A token makes 60 calls a minute and 1,000 a day, a person 120 a minute, and an
address 20 failed attempts a minute; past them, 429 with `Retry-After` and a JSON-RPC error. The
principal is rebuilt from the user row on every request, so a new role applies at once.
"""

import secrets
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from testkit.mcp import MCP, READ_WRITE, client, create_token, headers, message, post
from verve.core.clock import FrozenClock
from verve.core.ratelimit import Limit
from verve.mcp import transport
from verve.mcp.protocol import INVALID_REQUEST, MODERN, RATE_LIMITED
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona

CHALLENGE: Final = (
    'Bearer resource_metadata="http://localhost:8000/.well-known/oauth-protected-resource/mcp"'
)
DISCOVER: Final = "server/discover"
CALLS: Final = "SELECT status, error_code FROM ai.mcp_calls WHERE token_id = %s ORDER BY at, id"

type As = Callable[[Persona], dict[str, str]]


def assert_unauthenticated(response: httpx.Response) -> None:
    assert response.status_code == 401, response.text
    assert response.headers["www-authenticate"] == CHALLENGE
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["jsonrpc"] == "2.0"
    assert body["error"]["code"] == INVALID_REQUEST


def assert_rate_limited(response: httpx.Response) -> None:
    assert response.status_code == 429, response.text
    retry_after = int(response.headers["retry-after"])
    assert retry_after > 0
    error = response.json()["error"]
    assert error["code"] == RATE_LIMITED
    assert error["data"] == {"retryAfter": retry_after}


def made_up_token() -> str:
    """Return a value in a token's format that names no token."""
    return "vrv_pat_" + secrets.token_urlsafe(32)


@pytest.mark.parametrize(
    "authorization",
    [None, "", "Bearer", "Bearer ", "Basic dXNlcjpwYXNz", "Bearer vrv_pat_short", "made up"],
)
async def test_a_missing_or_malformed_header_is_401_with_the_challenge(
    api: httpx.AsyncClient, authorization: str | None
) -> None:
    if authorization is None:
        response = await post(api, None, DISCOVER)
    else:
        response = await post(api, None, DISCOVER, Authorization=authorization)

    assert_unauthenticated(response)


async def test_a_token_that_names_no_token_is_401(api: httpx.AsyncClient) -> None:
    response = await post(api, made_up_token(), DISCOVER)

    assert_unauthenticated(response)


async def test_a_token_in_the_query_string_counts_for_nothing(
    api: httpx.AsyncClient, as_: As
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA))

    response = await api.post(
        MCP,
        params={"access_token": token, "token": token},
        json=message(DISCOVER),
        headers=headers(None, DISCOVER),
    )

    assert_unauthenticated(response)


async def test_a_revoked_token_is_401(api: httpx.AsyncClient, as_: As) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA))
    assert (await post(api, token, DISCOVER)).status_code == 200

    await api.delete(f"/api/v1/me/tokens/{record['id']}", headers=as_(Persona.PRIYA))

    assert_unauthenticated(await post(api, token, DISCOVER))


async def test_an_expired_token_is_401(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), days=7)
    clock: FrozenClock = company_app.state.clock
    clock.advance(timedelta(days=6, hours=23))
    assert (await post(api, token, DISCOVER)).status_code == 200

    clock.advance(timedelta(hours=1, seconds=1))

    assert_unauthenticated(await post(api, token, DISCOVER))


async def test_a_deactivated_persons_token_is_401(
    api: httpx.AsyncClient, as_: As, company: Database
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA))
    ((user_id, version),) = fetch_all(
        company.owner_url,
        "SELECT id, version FROM app.users WHERE email = %s",
        (PERSONA_EMAILS[Persona.PRIYA],),
    )

    deactivated = await api.patch(
        f"/api/v1/admin/users/{user_id}",
        json={"is_active": False},
        headers=as_(Persona.KABIR) | {"If-Match": f'"{version}"'},
    )

    assert deactivated.status_code == 200, deactivated.text
    assert_unauthenticated(await post(api, token, DISCOVER))


async def test_the_metadata_names_the_resource_and_its_scopes(api: httpx.AsyncClient) -> None:
    nested = await api.get("/.well-known/oauth-protected-resource/mcp")
    root = await api.get("/.well-known/oauth-protected-resource")

    assert nested.status_code == root.status_code == 200
    assert nested.json() == root.json()
    document = nested.json()
    assert document["resource"] == "http://localhost:8000/mcp"
    assert document["bearer_methods_supported"] == ["header"]
    assert document["scopes_supported"] == [
        "hr.read",
        "hr.write",
        "pay.read.self",
        "knowledge.read",
        "recruiting.read",
        "analytics.read",
    ]
    assert "authorization_servers" not in document


async def test_the_61st_call_in_a_minute_is_429(
    api: httpx.AsyncClient, as_: As, company: Database
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA))
    for _ in range(60):
        assert (await post(api, token, DISCOVER)).status_code == 200

    limited = await post(api, token, DISCOVER)

    assert_rate_limited(limited)
    calls = fetch_all(company.owner_url, CALLS, (uuid.UUID(record["id"]),))
    assert len(calls) == 61
    assert calls[-1] == ("rate_limited", str(RATE_LIMITED))


async def test_the_1001st_call_in_a_day_is_429(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA))
    day = Limit("mcp:token:day", record["id"], transport.TOKEN_DAY_LIMIT, transport.DAY)
    for _ in range(999):
        await company_app.state.rate_limiter.check(day)
    assert (await post(api, token, DISCOVER)).status_code == 200

    assert_rate_limited(await post(api, token, DISCOVER))


async def test_a_person_makes_120_calls_a_minute_whatever_the_token(
    api: httpx.AsyncClient, as_: As
) -> None:
    tokens = [(await create_token(api, as_(Persona.ARJUN), name=f"E{n}"))[0] for n in range(3)]
    for token, calls in zip(tokens, (50, 50, 20), strict=True):
        for _ in range(calls):
            assert (await post(api, token, DISCOVER)).status_code == 200

    assert_rate_limited(await post(api, tokens[2], DISCOVER))
    # Another person is not affected.
    other, _ = await create_token(api, as_(Persona.PRIYA))
    assert (await post(api, other, DISCOVER)).status_code == 200


async def test_the_21st_failed_attempt_from_an_address_in_a_minute_is_429(
    api: httpx.AsyncClient,
) -> None:
    for _ in range(20):
        assert_unauthenticated(await post(api, made_up_token(), DISCOVER))

    assert_rate_limited(await post(api, made_up_token(), DISCOVER))


async def test_a_new_role_applies_to_the_next_request(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.ARJUN), scopes=READ_WRITE)
    ((user_id, version),) = fetch_all(
        company.owner_url,
        "SELECT id, version FROM app.users WHERE email = %s",
        (PERSONA_EMAILS[Persona.ARJUN],),
    )
    async with client(company_app, token) as mcp:
        before = {tool.name for tool in (await mcp.list_tools()).tools}
        demoted = await api.patch(
            f"/api/v1/admin/users/{user_id}",
            json={"role": "employee"},
            headers=as_(Persona.KABIR) | {"If-Match": f'"{version}"'},
        )
        assert demoted.status_code == 200, demoted.text
        after = {tool.name for tool in (await mcp.list_tools()).tools}

    assert before - after == {
        "list_my_approvals",
        "get_impact_brief",
        "team_calendar",
        "team_board",
        "decide_approval",
    }
    assert after < before


async def test_a_modern_request_carries_the_revision_it_speaks(
    api: httpx.AsyncClient, as_: As
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA))

    response = await post(api, token, DISCOVER)

    assert response.status_code == 200, response.text
    assert MODERN in response.json()["result"]["supportedVersions"]
