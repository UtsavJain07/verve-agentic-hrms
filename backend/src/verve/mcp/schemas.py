"""The MCP server's own shapes: the API's connection and activity models, and what a call carries.

`McpConnection` and `McpCall` are what Settings → AI connections reads (`/api/v1/me/mcp`).
`McpDeps` is what a request needs from the application, read from `app.state` once per request;
`McpRequest` is a verified request as a method's handler gets it, and `McpToolCall` and
`McpResult` are one `tools/call` going in and coming out. `McpActionReport` is the structured
content of every write tool's result and of `get_action_status`: where a change stands, and how
it ended.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm.gateway import Gateway
from verve.ai.tools.base import ActionResult, Scope, ToolArgs
from verve.core.bulkhead import AiBulkhead
from verve.core.clock import Clock
from verve.core.config import Settings
from verve.core.ids import IdFactory
from verve.core.ratelimit import RateLimiter
from verve.mcp.protocol import (
    CallToolParams,
    CallToolResult,
    ClientCapabilities,
    InputRequiredResult,
)
from verve.modules.approvals.mcp_actions import McpActionStatus, McpDecisionChannel
from verve.modules.identity.access_tokens import VerifiedToken
from verve.modules.payroll.rules import RulesBook

__all__ = [
    "ActionStatusArgs",
    "McpActionOutcome",
    "McpActionReport",
    "McpActionState",
    "McpActionStatus",
    "McpCall",
    "McpCallMethod",
    "McpCallStatus",
    "McpConnection",
    "McpDecisionChannel",
    "McpDeps",
    "McpLimits",
    "McpRequest",
    "McpResult",
    "McpScopeInfo",
    "McpToolCall",
]


class McpCallMethod(StrEnum):
    """The method an activity row records; `other` for anything the server does not answer."""

    DISCOVER = "server/discover"
    INITIALIZE = "initialize"
    PING = "ping"
    TOOLS_LIST = "tools/list"
    TOOLS_CALL = "tools/call"
    RESOURCES_LIST = "resources/list"
    RESOURCES_TEMPLATES_LIST = "resources/templates/list"
    RESOURCES_READ = "resources/read"
    PROMPTS_LIST = "prompts/list"
    PROMPTS_GET = "prompts/get"
    OTHER = "other"


class McpCallStatus(StrEnum):
    """How a call ended."""

    OK = "ok"
    ERROR = "error"
    DENIED = "denied"
    REFUSED = "refused"
    INPUT_REQUIRED = "input_required"
    APPROVAL_PENDING = "approval_pending"
    RATE_LIMITED = "rate_limited"


class McpActionState(StrEnum):
    """Where a change stands, as an MCP client reads it.

    `waiting_approval` is a change still waiting for its person's decision; the others are the
    change's own statuses.
    """

    WAITING_APPROVAL = "waiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTED = "executed"
    FAILED = "failed"


class _ApiModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class McpScopeInfo(_ApiModel):
    """One scope a token may hold, as the viewer's role sees it.

    Attributes:
        scope: The scope.
        label: Its name in words.
        description: What it lets a client do.
        tools: The tools it opens to the viewer, by name, in the registry's order.
        available: Whether the viewer may give a token this scope (it opens at least one tool).
    """

    scope: Scope
    label: str
    description: str
    tools: list[str]
    available: bool


class McpLimits(_ApiModel):
    """The calls one token may make.

    Attributes:
        per_minute: Calls a minute.
        per_day: Calls a day.
    """

    per_minute: int
    per_day: int


class McpConnection(_ApiModel):
    """What a person needs to connect an MCP client.

    Attributes:
        url: The MCP endpoint.
        protocol_versions: The protocol revisions it speaks, newest first.
        scopes: Every scope, with the tools it opens to the viewer.
        resources: The resources' URIs and templates.
        prompts: The prompts' names.
        limits: The rate limits per token.
    """

    url: str
    protocol_versions: list[str]
    scopes: list[McpScopeInfo]
    resources: list[str]
    prompts: list[str]
    limits: McpLimits


class McpCall(_ApiModel):
    """One MCP call, as its owner reads it; never its arguments or result.

    Attributes:
        id: The call's id.
        at: When it arrived.
        token_id: The token it used.
        token_name: That token's name.
        method: The method.
        target: The tool or prompt name, or the resource URI's template.
        status: How it ended.
        error_code: The error's code, if it failed.
        latency_ms: How long it took.
        client_name: The name the client gave itself.
        action_id: The change it proposed or settled, if any.
    """

    id: uuid.UUID
    at: datetime
    token_id: uuid.UUID
    token_name: str
    method: McpCallMethod
    target: str | None
    status: McpCallStatus
    error_code: str | None
    latency_ms: int = Field(ge=0)
    client_name: str | None
    action_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class McpDeps:
    """What an MCP request needs from the application, read from `app.state` once per request.

    Attributes:
        sessions: The application's sessions.
        clock: Business time.
        ids: New ids.
        gateway: The model gateway.
        rules: The payroll rules.
        analytics_sessions: The unpooled analytics sessions, if the process has them.
        rate_limiter: The rate limiter.
        settings: The settings.
        state_key: The key request states are signed with (`state.state_key`), derived from
            the secret this process signs its tokens with.
        bulkhead: The places for model-backed requests, which a model-backed tool's call holds.
    """

    sessions: async_sessionmaker[AsyncSession]
    clock: Clock
    ids: IdFactory
    gateway: Gateway
    rules: RulesBook
    analytics_sessions: async_sessionmaker[AsyncSession] | None
    rate_limiter: RateLimiter
    settings: Settings
    state_key: bytes = field(repr=False)
    bulkhead: AiBulkhead


@dataclass(frozen=True, slots=True)
class McpRequest:
    """One verified request, as a method's handler gets it.

    Attributes:
        verified: The token it came with, and its person.
        call_id: Its activity row's id.
        request_id: The HTTP request's id.
        client_ip: The client's address.
        protocol_version: The revision it speaks.
        params: Its params as sent; each handler parses its own.
        capabilities: The client capabilities it declared (none on a legacy request).
    """

    verified: VerifiedToken
    call_id: uuid.UUID
    request_id: str
    client_ip: str | None
    protocol_version: str
    params: dict[str, Any]
    capabilities: ClientCapabilities


@dataclass(frozen=True, slots=True)
class McpToolCall:
    """One `tools/call`, verified and parsed.

    Attributes:
        verified: The token it came with, and its person.
        call_id: Its activity row's id, which its tools and model calls carry as their run.
        request_id: The HTTP request's id.
        client_ip: The client's address.
        params: The call's params: name, arguments, and on a retry the answers and state.
        capabilities: The client capabilities the request declared.
    """

    verified: VerifiedToken
    call_id: uuid.UUID
    request_id: str
    client_ip: str | None
    params: CallToolParams
    capabilities: ClientCapabilities


@dataclass(frozen=True, slots=True)
class McpResult:
    """A `tools/call`'s result, with what its activity row records.

    Attributes:
        result: The result the client gets.
        status: How the call ended.
        action_id: The change it proposed or settled, if any.
        error_code: The error's code, if it failed.
        guard_flagged: Whether the screen flagged its arguments.
    """

    result: CallToolResult | InputRequiredResult
    status: McpCallStatus
    action_id: uuid.UUID | None = None
    error_code: str | None = None
    guard_flagged: bool = False


class McpActionOutcome(_ApiModel):
    """How a confirmed change ended.

    Attributes:
        action_id: The change.
        status: `executed` or `failed` once run; else where it stands.
        result: The tool's action result, once executed.
        error_code: The error's code, if it failed.
        message: The error's message, if it failed.
    """

    action_id: uuid.UUID
    status: McpActionStatus
    result: dict[str, Any] | None = None
    error_code: str | None = None
    message: str | None = None


class ActionStatusArgs(ToolArgs):
    """The arguments of `get_action_status`.

    Attributes:
        action_id: The change, as a write tool's result named it.
    """

    action_id: uuid.UUID = Field(description="The change's id, from the write tool's result.")


class McpActionReport(BaseModel):
    """Where a change proposed over MCP stands: a write tool's structured result.

    Attributes:
        action_id: The change, to ask `get_action_status` about.
        status: Where it stands.
        tool: The write tool.
        summary: One line saying what it does.
        result: How carrying it out went, once it ran (the record made or changed).
        error_code: The problem's slug, when it failed.
        message: A sentence about the outcome, safe to show.
        approve_url: Where its person approves it, while it waits in the inbox.
        expires_at: When it expires if nobody decides, while it waits.
    """

    model_config = ConfigDict(frozen=True)

    action_id: uuid.UUID
    status: McpActionState
    tool: str
    summary: str
    result: ActionResult | None = None
    error_code: str | None = None
    message: str | None = None
    approve_url: str | None = None
    expires_at: datetime | None = None
