"""Journey 11: a manager decides a leave request from their editor's agent, over MCP.

Arjun creates a token through the API, and Priya asks for leave next week. Arjun's client, which
can show a confirmation form, discovers the server, lists the tools, finds Priya's request on the
team calendar and among Arjun's approvals, and asks to approve it; the form names Priya and the
dates, and approving runs the decision, audited on the `mcp` channel with the token. Without a
form the decision waits in Arjun's own inbox and runs when Arjun approves it there. Revoking the
token ends the connection.
"""

import json
import uuid
from collections.abc import Callable
from datetime import date
from typing import Any, Final

import httpx
from fastapi import FastAPI

from testkit.databases import Database, fetch_all
from testkit.leave import application, apply
from testkit.leave import decide as decide_in_inbox
from testkit.mcp import READ_WRITE, approve, asked, client, complete, create_token
from testkit.people import leave_type_id
from verve.modules.identity.schemas import Persona

APPROVAL: Final = "SELECT status, decided_by FROM app.approvals WHERE id = %s"
LEAVE: Final = "SELECT status FROM app.leave_requests WHERE id = %s"
ARJUNS_AUDIT: Final = (
    "SELECT DISTINCT channel, token_id FROM audit.audit_log "
    "WHERE actor_user_id = %s AND entity_id = ANY(%s)"
)

type As = Callable[[Persona], dict[str, str]]


async def priyas_request(
    api: httpx.AsyncClient, as_: As, company: Database, start: date, end: date
) -> dict[str, Any]:
    """Ask for casual leave as Priya, through the API; return the request."""
    casual = leave_type_id(company.owner_url, "CL")
    response = await apply(api, as_(Persona.PRIYA), application(casual, start, end))
    assert response.status_code == 201, response.text
    request: dict[str, Any] = response.json()
    return request


def reference_in(approvals: dict[str, Any], code: str) -> dict[str, Any]:
    lines: list[dict[str, Any]] = [
        line for line in approvals["approvals"] if line["reference"] == code
    ]
    (line,) = lines
    return line


async def test_arjun_approves_priyas_leave_from_the_editor(
    api: httpx.AsyncClient,
    as_: As,
    company: Database,
    company_app: FastAPI,
) -> None:
    arjun = as_(Persona.ARJUN)
    token, record = await create_token(api, arjun, name="VS Code", scopes=READ_WRITE, days=30)
    leave = await priyas_request(api, as_, company, date(2026, 11, 3), date(2026, 11, 4))

    async with client(company_app, token) as mcp:
        discovered = await mcp.discover()
        tools = [tool.name for tool in (await mcp.list_tools()).tools]
        calendar = complete(
            await mcp.call_tool(
                "team_calendar", {"start_date": "2026-11-02", "end_date": "2026-11-06"}
            )
        )
        approvals = complete(await mcp.call_tool("list_my_approvals", {}))
        line = reference_in(approvals.structured_content, leave["code"])
        decision = {"approval": line["reference"], "decision": "approve"}
        form = asked(await mcp.call_tool("decide_approval", decision))
        assert form.input_requests is not None
        message = form.input_requests["confirm"].params.message
        done = complete(await mcp.call_tool("decide_approval", decision, answer=approve()))

    assert discovered.instructions
    assert {"team_calendar", "list_my_approvals", "decide_approval"} <= set(tools)
    absences = calendar.structured_content["absences"]
    assert any(absence["name"] == "Priya Nair" for absence in absences)
    assert "Priya Nair" in line["requester"]
    assert "Priya Nair" in message
    assert "3 Nov" in message
    assert "4 Nov" in message
    assert done.structured_content["status"] == "executed"

    ((arjun_id,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.users WHERE email = 'arjun.mehta@example.com'"
    )
    approval_id = uuid.UUID(leave["approval_id"])
    assert fetch_all(company.owner_url, APPROVAL, (approval_id,)) == [("approved", arjun_id)]
    assert fetch_all(company.owner_url, LEAVE, (uuid.UUID(leave["id"]),)) == [("approved",)]
    audited = fetch_all(
        company.owner_url, ARJUNS_AUDIT, (arjun_id, [approval_id, uuid.UUID(leave["id"])])
    )
    assert audited == [("mcp", uuid.UUID(record["id"]))]

    activity = await api.get("/api/v1/me/mcp/activity", headers=arjun)
    calls = [(item["method"], item["target"]) for item in reversed(activity.json()["items"])]
    assert calls == [
        ("server/discover", None),
        ("tools/list", None),
        ("tools/call", "team_calendar"),
        ("tools/call", "list_my_approvals"),
        ("tools/call", "decide_approval"),
        ("tools/call", "decide_approval"),
        ("tools/call", "decide_approval"),
    ]


async def test_without_a_form_arjun_approves_in_the_inbox_and_revoking_ends_it(
    api: httpx.AsyncClient,
    as_: As,
    company: Database,
    company_app: FastAPI,
) -> None:
    arjun = as_(Persona.ARJUN)
    token, record = await create_token(api, arjun, name="VS Code", scopes=READ_WRITE, days=30)
    leave = await priyas_request(api, as_, company, date(2026, 11, 10), date(2026, 11, 11))

    async with client(company_app, token, elicitation=False) as mcp:
        approvals = complete(await mcp.call_tool("list_my_approvals", {}))
        line = reference_in(approvals.structured_content, leave["code"])
        waiting = complete(
            await mcp.call_tool(
                "decide_approval", {"approval": line["reference"], "decision": "approve"}
            )
        )
        report = waiting.structured_content
        assert report["status"] == "waiting_approval"

        mine = await api.get("/api/v1/approvals", params={"mine": "true"}, headers=arjun)
        (inbox,) = [
            item
            for item in mine.json()["items"]
            if item["subject_type"] == "mcp_action" and item["subject_id"] == report["action_id"]
        ]
        assert "Priya Nair" in json.dumps(inbox["mcp_action"]["preview"])
        decided = await decide_in_inbox(api, arjun, inbox["id"], "approve")
        assert decided.status_code == 200, decided.text
        status = complete(
            await mcp.call_tool("get_action_status", {"action_id": report["action_id"]})
        )
        assert status.structured_content["status"] == "executed"

        revoked = await api.delete(f"/api/v1/me/tokens/{record['id']}", headers=arjun)
        assert revoked.status_code == 204
        after = await mcp.raw("ping")

    assert fetch_all(company.owner_url, LEAVE, (uuid.UUID(leave["id"]),)) == [("approved",)]
    assert after.status_code == 401
