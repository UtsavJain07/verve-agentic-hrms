"""Scope enforcement per tool, for every persona and every scope, over the tool exposure table.

For each persona and each scope (`hr.write` with the `hr.read` it needs), `tools/list` lists
exactly the tools the table opens to the persona's role, and every other tool is the unknown-tool
error: logged as `denied`, recorded as a `tool_scope` guardrail event, and with nothing written.
A token that only reads triggers no write by any path: not the write tools, not
`get_action_status`, not a prompt and not a resource.
"""

import uuid
from collections.abc import Callable
from typing import Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database
from testkit.mcp import client, count, create_token, slug_of, write_digests
from verve.mcp import transport
from verve.mcp.client import McpClient, McpClientError
from verve.mcp.protocol import INVALID_PARAMS
from verve.modules.identity.schemas import Persona

HR_READ: Final = frozenset(
    {
        "find_people",
        "get_attendance_month",
        "get_impact_brief",
        "get_leave_balances",
        "get_leave_request",
        "get_person",
        "list_announcements",
        "list_departments",
        "list_holidays",
        "list_leave_types",
        "list_my_approvals",
        "list_my_goals",
        "list_my_leave_requests",
        "list_my_onboarding_tasks",
        "list_reviews",
        "list_team",
        "preview_leave",
        "team_board",
        "team_calendar",
        "who_is_out",
    }
)
# The reads that need `leave.approve`, which an employee lacks.
APPROVERS_READS: Final = frozenset(
    {"list_my_approvals", "get_impact_brief", "team_calendar", "team_board"}
)
HR_WRITE: Final = frozenset(
    {"request_leave", "cancel_leave_request", "request_regularisation", "decide_approval"}
)
PAY: Final = frozenset({"list_my_payslips", "explain_payslip"})
KNOWLEDGE: Final = frozenset({"search_policies"})
RECRUITING: Final = frozenset(
    {"list_requisitions", "get_pipeline", "list_screenings", "get_screening", "list_my_interviews"}
)
ANALYTICS: Final = frozenset({"ask_data", "get_dashboard"})
ACTION_STATUS: Final = "get_action_status"
EVERY_TOOL: Final = HR_READ | HR_WRITE | PAY | KNOWLEDGE | RECRUITING | ANALYTICS | {ACTION_STATUS}

# The table: what each scope opens to an employee, and to everyone else.
EMPLOYEE: Final[dict[str, frozenset[str] | None]] = {
    "hr.read": HR_READ - APPROVERS_READS,
    "hr.write": (HR_READ - APPROVERS_READS) | (HR_WRITE - {"decide_approval"}) | {ACTION_STATUS},
    "pay.read.self": PAY,
    "knowledge.read": KNOWLEDGE,
    "recruiting.read": frozenset({"list_my_interviews"}),
    "analytics.read": None,
}
OTHERS: Final[dict[str, frozenset[str] | None]] = {
    "hr.read": HR_READ,
    "hr.write": HR_READ | HR_WRITE | {ACTION_STATUS},
    "pay.read.self": PAY,
    "knowledge.read": KNOWLEDGE,
    "recruiting.read": RECRUITING,
    "analytics.read": ANALYTICS,
}
TABLE: Final[dict[Persona, dict[str, frozenset[str] | None]]] = {
    Persona.PRIYA: EMPLOYEE,
    Persona.ARJUN: OTHERS,
    Persona.MEERA: OTHERS,
    Persona.ROHAN: OTHERS,
    Persona.KABIR: OTHERS,
}
SCOPES: Final = {"hr.write": ["hr.read", "hr.write"]}
DENIALS: Final = (
    "SELECT count(*) FROM ai.guardrail_events WHERE token_id = %s AND channel = 'mcp' "
    "AND \"check\" = 'tool_scope' AND action = 'block'"
)
DENIED_CALLS: Final = (
    "SELECT count(*) FROM ai.mcp_calls WHERE token_id = %s AND status = 'denied' "
    "AND error_code = %s"
)
ACTIONS: Final = "SELECT count(*) FROM ai.mcp_actions"

type As = Callable[[Persona], dict[str, str]]


@pytest.fixture(autouse=True)
def roomy_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lift the per-minute limits: these tests make hundreds of calls in one frozen minute."""
    monkeypatch.setattr(transport, "TOKEN_LIMIT", 10_000)
    monkeypatch.setattr(transport, "USER_LIMIT", 10_000)


async def refusal(mcp: McpClient, name: str) -> int:
    """Call a tool with no arguments; return the JSON-RPC code it is refused with."""
    with pytest.raises(McpClientError) as refused:
        await mcp.request("tools/call", {"name": name, "arguments": {}})
    return refused.value.code


@pytest.mark.parametrize("persona", list(TABLE))
async def test_each_scope_lists_its_tools_and_refuses_every_other(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI, persona: Persona
) -> None:
    for scope, expected in TABLE[persona].items():
        scopes = SCOPES.get(scope, [scope])
        if expected is None:
            body = {"name": scope, "scopes": scopes}
            refused = await api.post("/api/v1/me/tokens", json=body, headers=as_(persona))
            assert refused.status_code == 422, refused.text
            assert slug_of(refused) == "scope-not-available"
            continue
        token, record = await create_token(api, as_(persona), name=scope, scopes=scopes)
        async with client(company_app, token) as mcp:
            listed = [tool.name for tool in (await mcp.list_tools()).tools]
            codes = {name: await refusal(mcp, name) for name in sorted(EVERY_TOOL - expected)}

        assert set(listed) == expected, scope
        assert len(listed) == len(expected)
        if ACTION_STATUS in expected:
            assert listed[-1] == ACTION_STATUS
        assert set(codes.values()) <= {INVALID_PARAMS}, scope
        token_id = uuid.UUID(record["id"])
        assert count(company.owner_url, DENIALS, token_id) == len(codes), scope
        assert count(company.owner_url, DENIED_CALLS, token_id, str(INVALID_PARAMS)) == len(codes)


async def test_a_token_that_only_reads_triggers_no_write_by_any_path(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    before = write_digests(company.owner_url)
    token, _ = await create_token(api, as_(Persona.ARJUN), scopes=["hr.read"])
    casual = {
        "leave_type": "CL",
        "start_date": "2026-10-29",
        "end_date": "2026-10-30",
        "reason": "Family function",
    }
    calls = {
        "request_leave": casual,
        "cancel_leave_request": {"request": "LR-0001"},
        "request_regularisation": {
            "work_date": "2026-10-23",
            "check_in": "09:30",
            "check_out": "18:00",
            "mode": "office",
        },
        "decide_approval": {"approval": "LR-0001", "decision": "approve"},
        ACTION_STATUS: {"action_id": str(uuid.uuid4())},
    }

    async with client(company_app, token) as mcp:
        for name, arguments in calls.items():
            with pytest.raises(McpClientError) as refused:
                await mcp.call_tool(name, arguments)
            assert refused.value.code == INVALID_PARAMS, name
        with pytest.raises(McpClientError) as prompt:
            await mcp.get_prompt("draft_leave_request", {"dates": "29-30 October 2026"})
        assert prompt.value.code == INVALID_PARAMS
        for uri in ("verve://me/profile", "verve://me/team"):
            assert (await mcp.read_resource(uri)).contents

    assert count(company.owner_url, ACTIONS) == 0
    assert write_digests(company.owner_url) == before
