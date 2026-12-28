"""What an MCP request works with: the application's parts, and the tool context of a call.

`deps_from_state` reads the application's state once per request. `call_context` is the request
context of a token's work (the person, on the `mcp` channel, with the token), and `tool_context`
the tool context its tool calls run with: the call's activity id is the run their ledger rows
name, so a model call made by `ask_data` or `search_policies` points to the MCP call.
"""

import uuid
from typing import Any, Final

from verve.ai.tools.base import ToolContext
from verve.core.context import RequestContext, mcp_context
from verve.mcp.schemas import McpDeps
from verve.mcp.state import state_key
from verve.modules.identity.access_tokens import VerifiedToken

# The task a call's tools work under: an MCP call is one task of its own.
TASK_ID: Final = "t1"


def deps_from_state(state: Any) -> McpDeps:
    """Return what a request needs, from the application's state (filled by its lifespan).

    Args:
        state: The application's `state`.

    Returns:
        The request's dependencies.
    """
    return McpDeps(
        sessions=state.sessions,
        clock=state.clock,
        ids=state.ids,
        gateway=state.gateway,
        rules=state.payroll_rules,
        analytics_sessions=state.analytics_sessions,
        rate_limiter=state.rate_limiter,
        settings=state.settings,
        state_key=state_key(state.jwt_secret.get_secret_value()),
        bulkhead=state.bulkhead,
    )


def call_context(
    verified: VerifiedToken, *, request_id: str | None, client_ip: str | None
) -> RequestContext:
    """Return the request context a token's work runs in: its person, on the `mcp` channel."""
    return mcp_context(
        verified.principal,
        token_id=verified.token_id,
        request_id=request_id,
        client_ip=client_ip,
    )


def tool_context(deps: McpDeps, context: RequestContext, *, run_id: uuid.UUID) -> ToolContext:
    """Return the tool context of one call's tools.

    Args:
        deps: The request's dependencies.
        context: The token's request context (`call_context`).
        run_id: The run the tools' ledger rows name: the call's activity id.

    Returns:
        The tool context, dated by the clock's local date.
    """
    return ToolContext(
        sessions=deps.sessions,
        context=context,
        clock=deps.clock,
        ids=deps.ids,
        gateway=deps.gateway,
        rules=deps.rules,
        today=deps.clock.today(),
        run_id=run_id,
        task_id=TASK_ID,
        analytics_sessions=deps.analytics_sessions,
        run_budget=None,
    )
