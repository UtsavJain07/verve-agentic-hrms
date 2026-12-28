"""MCP calls of model-backed tools hold a place of the AI bulkhead; other tools never wait.

With every place taken, the call is answered 503 with `Retry-After`, as a JSON-RPC rate limit.
"""

from __future__ import annotations

import inspect
import json
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from verve.ai.tools import REGISTRY
from verve.ai.tools.base import ToolContext, ToolResult
from verve.core.bulkhead import AiKind
from verve.core.errors import AiBusy
from verve.mcp import tools, transport
from verve.mcp.protocol import RATE_LIMITED
from verve.mcp.schemas import McpCallStatus, McpDeps


class RecordingBulkhead:
    """Counts the places taken, and says whether one is held at a moment."""

    def __init__(self) -> None:
        self.kinds: list[AiKind] = []
        self.held = False

    @asynccontextmanager
    async def slot(self, kind: AiKind) -> AsyncIterator[None]:
        self.kinds.append(kind)
        self.held = True
        try:
            yield
        finally:
            self.held = False


def test_the_model_backed_tools_are_where_the_tools_call_the_gateway() -> None:
    module_of = {tool.name: inspect.getmodule(tool.run) for tool in REGISTRY.tools}
    calling = {m for m in module_of.values() if "ctx.gateway" in inspect.getsource(m)}
    assert set(module_of) >= tools.MODEL_BACKED
    assert {module_of[name] for name in tools.MODEL_BACKED} == calling
    assert {"search_policies", "ask_data"} == tools.MODEL_BACKED


@pytest.mark.parametrize(
    ("name", "holds"),
    [("search_policies", True), ("ask_data", True), ("get_person", False)],
)
async def test_only_a_model_backed_tool_holds_a_place_while_it_runs(
    monkeypatch: pytest.MonkeyPatch, name: str, *, holds: bool
) -> None:
    bulkhead = RecordingBulkhead()
    seen: list[bool] = []
    done = cast("ToolResult", object())

    async def fake_call_tool(ctx: ToolContext, tool: str, args: Mapping[str, Any]) -> ToolResult:
        del ctx, args
        assert tool == name
        seen.append(bulkhead.held)
        return done

    monkeypatch.setattr(tools, "call_tool", fake_call_tool)
    deps = cast("McpDeps", type("Deps", (), {"bulkhead": bulkhead})())

    result = await tools.run_tool(deps, cast("ToolContext", object()), name, {})

    assert result is done
    assert seen == [holds]
    assert bulkhead.kinds == ([AiKind.MCP_TOOL] if holds else [])
    assert not bulkhead.held


async def test_a_full_bulkhead_answers_503_with_retry_after_not_an_internal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def admit(*_args: object) -> tuple[object, object, object]:
        return object(), object(), {"jsonrpc": "2.0", "id": 7, "method": "tools/call"}

    class Rpc:
        id = 7

    async def busy(*_args: object) -> object:
        raise AiBusy

    monkeypatch.setattr(transport, "_admit", admit)
    monkeypatch.setattr(transport, "_request", lambda *_args: Rpc())
    monkeypatch.setattr(transport, "_verified_request", lambda *_args: object())
    monkeypatch.setattr(transport, "_dispatch", busy)
    exchange = transport._Exchange(
        request_id="req-00000001", client_ip=None, started=time.perf_counter(), at=datetime.now(UTC)
    )

    response = await transport._answer(
        cast(Any, object()), cast(Any, object()), exchange, uuid.uuid4()
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    body = json.loads(bytes(response.body))
    assert body["id"] == 7
    assert body["error"]["code"] == RATE_LIMITED
    assert body["error"]["data"]["retryAfter"] == 5
    assert exchange.status is McpCallStatus.RATE_LIMITED
