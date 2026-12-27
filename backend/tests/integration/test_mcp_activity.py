"""The activity log of MCP calls, and what Settings → AI connections reads about connecting.

Every request that names a valid token writes one `ai.mcp_calls` row, a failed or refused one
included, holding the method, the target and how it ended, never an argument's value. A person
reads only their own calls; the nightly prune removes those older than 30 days.
`GET /me/mcp` tells a person the MCP URL, the revisions, each scope's tools for their role, the
resources, prompts and limits.
"""

import contextlib
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Final

import httpx
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.mcp import READ_WRITE, asked, client, count, create_token
from verve.jobs.schedules import prune
from verve.mcp.client import McpClientError
from verve.modules.identity.schemas import Persona

ACTIVITY: Final = "/api/v1/me/mcp/activity"
ROWS: Final = "SELECT t::text FROM ai.mcp_calls t WHERE token_id = %s"
CALLS: Final = "SELECT method, target, status FROM ai.mcp_calls WHERE token_id = %s ORDER BY at, id"
SECRET_REASON: Final = "Sister's wedding in Kochi"
SECRET_QUERY: Final = "How many days of paternity leave do I get?"

type As = Callable[[Persona], dict[str, str]]


async def test_every_request_writes_one_row_without_any_argument_value(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    scopes = [*READ_WRITE, "knowledge.read"]
    token, record = await create_token(api, as_(Persona.PRIYA), scopes=scopes)
    casual = {
        "leave_type": "CL",
        "start_date": "2026-10-29",
        "end_date": "2026-10-30",
        "reason": SECRET_REASON,
    }

    async with client(company_app, token) as mcp:
        await mcp.discover()
        await mcp.list_tools()
        asked(await mcp.call_tool("request_leave", casual))
        await mcp.call_tool("search_policies", {"query": SECRET_QUERY})
        await mcp.read_resource("verve://policies/leave-policy")
        with contextlib.suppress(McpClientError):
            await mcp.call_tool("decide_approval", {"approval": "LR-0001", "decision": "approve"})
        await mcp.raw("no/such/method")
        notified = await mcp.post(b'{"jsonrpc": "2.0", "method": "notifications/initialized"}')
    assert notified.status_code == 202

    token_id = uuid.UUID(record["id"])
    assert fetch_all(company.owner_url, CALLS, (token_id,)) == [
        ("server/discover", None, "ok"),
        ("tools/list", None, "ok"),
        ("tools/call", "request_leave", "input_required"),
        ("tools/call", "search_policies", "ok"),
        ("resources/read", "verve://policies/{doc_key}", "ok"),
        ("tools/call", "decide_approval", "denied"),
        ("other", None, "error"),
    ]
    rows = " ".join(row for (row,) in fetch_all(company.owner_url, ROWS, (token_id,)))
    for value in (SECRET_REASON, SECRET_QUERY, "leave-policy", "2026-10-29", "LR-0001", token):
        assert value not in rows


async def test_a_person_reads_only_their_own_calls_newest_first(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    priyas, priya_record = await create_token(api, as_(Persona.PRIYA), name="Priya's editor")
    second, second_record = await create_token(api, as_(Persona.PRIYA), name="Laptop")
    arjuns, _ = await create_token(api, as_(Persona.ARJUN))
    for token in (priyas, second, arjuns):
        async with client(company_app, token) as mcp:
            await mcp.discover()
            await mcp.list_tools()

    mine = await api.get(ACTIVITY, headers=as_(Persona.PRIYA))
    one = await api.get(
        ACTIVITY, params={"token_id": second_record["id"]}, headers=as_(Persona.PRIYA)
    )
    theirs = await api.get(ACTIVITY, headers=as_(Persona.ARJUN))

    assert mine.status_code == one.status_code == theirs.status_code == 200
    items = mine.json()["items"]
    assert [item["method"] for item in items] == ["tools/list", "server/discover"] * 2
    assert [item["token_name"] for item in items] == ["Laptop", "Laptop"] + ["Priya's editor"] * 2
    assert {item["token_id"] for item in items} == {priya_record["id"], second_record["id"]}
    first = items[0]
    assert set(first) == {
        "id",
        "at",
        "token_id",
        "token_name",
        "method",
        "target",
        "status",
        "error_code",
        "latency_ms",
        "client_name",
        "action_id",
    }
    assert first["client_name"] == "verve-mcp-client"
    assert [item["token_id"] for item in one.json()["items"]] == [second_record["id"]] * 2
    assert len(theirs.json()["items"]) == 2
    others = await api.get(
        ACTIVITY, params={"token_id": priya_record["id"]}, headers=as_(Persona.ARJUN)
    )
    assert others.json()["items"] == []


async def test_a_change_names_its_action_in_the_activity(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    casual = {
        "leave_type": "CL",
        "start_date": "2026-10-29",
        "end_date": "2026-10-30",
        "reason": "Family function",
    }
    async with client(company_app, token, elicitation=False) as mcp:
        waiting = await mcp.call_tool("request_leave", casual)

    (item,) = (await api.get(ACTIVITY, headers=as_(Persona.PRIYA))).json()["items"]
    assert item["status"] == "approval_pending"
    assert item["action_id"] == waiting.structured_content["action_id"]  # type: ignore[union-attr]


async def test_the_prune_removes_calls_older_than_30_days(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, jobs: Jobs
) -> None:
    token, record = await create_token(api, as_(Persona.PRIYA))
    async with client(company_app, token) as mcp:
        await mcp.discover()
    now = company_app.state.clock.now()
    token_id = uuid.UUID(record["id"])

    kept = await prune(jobs.deps, now + timedelta(days=29))
    assert (
        count(company.owner_url, "SELECT count(*) FROM ai.mcp_calls WHERE token_id = %s", token_id)
        == 1
    )
    pruned = await prune(jobs.deps, now + timedelta(days=31))

    assert kept.mcp_calls == 0
    assert pruned.mcp_calls == 1
    assert (
        count(company.owner_url, "SELECT count(*) FROM ai.mcp_calls WHERE token_id = %s", token_id)
        == 0
    )


async def test_settings_learn_how_to_connect_for_the_persons_role(
    api: httpx.AsyncClient, as_: As
) -> None:
    priya = await api.get("/api/v1/me/mcp", headers=as_(Persona.PRIYA))
    arjun = await api.get("/api/v1/me/mcp", headers=as_(Persona.ARJUN))

    assert priya.status_code == arjun.status_code == 200
    connection = priya.json()
    assert connection["url"] == "http://localhost:8000/mcp"
    assert connection["protocol_versions"] == ["2026-07-28", "2025-11-25", "2025-06-18"]
    assert connection["resources"] == [
        "verve://me/profile",
        "verve://me/team",
        "verve://policies/{doc_key}",
    ]
    assert connection["prompts"] == [
        "draft_leave_request",
        "summarise_team_attendance",
        "explain_my_payslip",
    ]
    assert connection["limits"] == {"per_minute": 60, "per_day": 1000}
    scopes = {scope["scope"]: scope for scope in connection["scopes"]}
    assert list(scopes) == [
        "hr.read",
        "hr.write",
        "pay.read.self",
        "knowledge.read",
        "recruiting.read",
        "analytics.read",
    ]
    assert len(scopes["hr.read"]["tools"]) == 16
    assert scopes["hr.write"]["tools"] == [
        *[name for name in scopes["hr.write"]["tools"] if name != "get_action_status"],
        "get_action_status",
    ]
    assert len(scopes["hr.write"]["tools"]) == 4
    assert (scopes["analytics.read"]["available"], scopes["analytics.read"]["tools"]) == (
        False,
        [],
    )
    assert all(scope["available"] for name, scope in scopes.items() if name != "analytics.read")
    managers = {scope["scope"]: scope for scope in arjun.json()["scopes"]}
    assert len(managers["hr.read"]["tools"]) == 20
    assert len(managers["hr.write"]["tools"]) == 5
    assert managers["analytics.read"]["available"] is True
    assert managers["analytics.read"]["tools"] == ["ask_data", "get_dashboard"]
