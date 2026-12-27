"""The MCP contract, driven method by method through Verve's own client over ASGI.

Discovery, the tool list and calls (a read, a write through each confirmation path, the errors),
resources, prompts, a legacy ping and a notification: each answers in the 2026-07-28 shapes, and
each result validates against what the server declares for it.
"""

from collections.abc import Callable
from typing import Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.mcp import READ_WRITE, approve, asked, client, complete, create_token, reject
from verve.ai.tools import REGISTRY
from verve.mcp.client import McpClient, McpClientError
from verve.mcp.protocol import (
    HEADER_MISMATCH,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    MODERN,
    CacheScope,
    ElicitRequest,
    ElicitResult,
    ResultType,
)
from verve.mcp.schemas import McpActionReport
from verve.modules.identity.schemas import Persona

EVERY_SCOPE: Final = [
    "hr.read",
    "hr.write",
    "pay.read.self",
    "knowledge.read",
    "recruiting.read",
    "analytics.read",
]
CASUAL: Final = {
    "leave_type": "CL",
    "start_date": "2026-10-29",
    "end_date": "2026-10-30",
    "reason": "Family function",
}
# Other days, so a second request does not overlap the first.
LATER: Final = CASUAL | {"start_date": "2026-11-19", "end_date": "2026-11-19"}

type As = Callable[[Persona], dict[str, str]]


@pytest.fixture
async def mcp(api: httpx.AsyncClient, as_: As, company_app: FastAPI) -> McpClient:
    """Arjun's client, holding every scope and declaring form elicitation."""
    token, _ = await create_token(api, as_(Persona.ARJUN), scopes=EVERY_SCOPE)
    return client(company_app, token)


async def test_discovery_and_the_tool_list(mcp: McpClient) -> None:
    async with mcp:
        discovered = await mcp.discover()
        listed = await mcp.list_tools()

    assert discovered.supported_versions[0] == MODERN
    assert discovered.cache_scope is CacheScope.PRIVATE
    assert discovered.meta is not None
    names = [tool.name for tool in REGISTRY.tools]
    assert [tool.name for tool in listed.tools] == [*names, "get_action_status"]
    assert listed.ttl_ms == 300_000
    assert listed.next_cursor is None
    for tool in listed.tools:
        assert tool.input_schema["type"] == "object"
        assert tool.output_schema is not None
        assert tool.annotations is not None
        assert tool.annotations.open_world_hint is False


async def test_a_read_validates_against_its_declared_result(mcp: McpClient) -> None:
    async with mcp:
        balances = complete(await mcp.call_tool("get_leave_balances", {}))
        team = complete(await mcp.call_tool("list_team", {}))

    for name, result in (("get_leave_balances", balances), ("list_team", team)):
        tool = REGISTRY.get(name)
        assert tool is not None
        tool.result_model.model_validate(result.structured_content)
    assert balances.result_type is ResultType.COMPLETE


async def test_a_write_through_the_form_approved_and_rejected(mcp: McpClient) -> None:
    async with mcp:
        first = asked(await mcp.call_tool("request_leave", CASUAL))
        approved = complete(await mcp.call_tool("request_leave", CASUAL, answer=approve("ok")))
        rejected = complete(await mcp.call_tool("request_leave", LATER, answer=reject()))

    assert first.input_requests is not None
    (form,) = first.input_requests.values()
    assert form.method == "elicitation/create"
    assert form.params.mode == "form"
    executed = McpActionReport.model_validate(approved.structured_content)
    assert executed.status == "executed"
    assert executed.result is not None
    assert McpActionReport.model_validate(rejected.structured_content).status == "rejected"


async def test_a_write_without_elicitation_waits_and_reports_its_status(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.ARJUN), scopes=READ_WRITE)

    async with client(company_app, token, elicitation=False) as mcp:
        waiting = complete(await mcp.call_tool("request_leave", CASUAL, answer=approve()))
        report = McpActionReport.model_validate(waiting.structured_content)
        status = complete(
            await mcp.call_tool("get_action_status", {"action_id": str(report.action_id)})
        )

    assert report.status == "waiting_approval"
    assert report.approve_url is not None
    assert McpActionReport.model_validate(status.structured_content) == report


async def test_errors_reach_the_client_as_json_rpc_errors(mcp: McpClient) -> None:
    async with mcp:
        with pytest.raises(McpClientError) as unknown_tool:
            await mcp.call_tool("drop_tables", {})
        with pytest.raises(McpClientError) as no_name:
            await mcp.request("tools/call", {"arguments": {}})
        with pytest.raises(McpClientError) as unknown_method:
            await mcp.request("resources/subscribe", {"uri": "verve://me/profile"})
        invalid = complete(await mcp.call_tool("preview_leave", {"leave_type": 7}))

    assert unknown_tool.value.code == INVALID_PARAMS
    # Without a name there is nothing for the `Mcp-Name` header to mirror.
    assert no_name.value.code == HEADER_MISMATCH
    assert (unknown_method.value.code, unknown_method.value.status) == (METHOD_NOT_FOUND, 404)
    assert invalid.is_error


async def test_resources_and_prompts(mcp: McpClient) -> None:
    async with mcp:
        resources = await mcp.request("resources/list", {})
        templates = await mcp.request("resources/templates/list", {})
        profile = await mcp.read_resource("verve://me/profile")
        prompts = await mcp.request("prompts/list", {})
        prompt = await mcp.get_prompt("explain_my_payslip", {"month": "2026-09"})

    assert {item["uri"] for item in resources["resources"]} >= {
        "verve://me/profile",
        "verve://me/team",
    }
    assert templates["resourceTemplates"][0]["uriTemplate"] == "verve://policies/{doc_key}"
    assert profile.contents[0].mime_type == "application/json"
    assert [item["name"] for item in prompts["prompts"]] == [
        "draft_leave_request",
        "summarise_team_attendance",
        "explain_my_payslip",
    ]
    assert prompt.messages[0].role == "user"


async def test_a_legacy_ping_and_a_notification(mcp: McpClient) -> None:
    async with mcp:
        pinged = await mcp.raw("ping")
        notified = await mcp.post(b'{"jsonrpc": "2.0", "method": "notifications/cancelled"}')

    assert pinged.status_code == 200
    assert pinged.json()["result"] == {"resultType": "complete"}
    assert notified.status_code == 202
    assert notified.content == b""


async def test_the_client_answers_with_the_persons_decision(mcp: McpClient) -> None:
    seen: list[str] = []

    def answer(request: ElicitRequest) -> ElicitResult:
        seen.append(request.params.message)
        return approve()(request)

    async with mcp:
        done = complete(await mcp.call_tool("request_leave", CASUAL, answer=answer))

    assert len(seen) == 1
    assert seen[0].startswith("Casual leave")
    assert done.structured_content["status"] == "executed"
