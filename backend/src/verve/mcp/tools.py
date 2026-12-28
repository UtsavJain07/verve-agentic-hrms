"""The tools a token sees, how they are described, and how a call to one runs.

A token sees the tools its person may call (`ToolRegistry.for_principal`) within its scopes, in the
registry's order, with `get_action_status` last when it holds `hr.write`. Each is described with
the registry's own description and argument schema, its result's schema and hints from its
effect. A read runs at once and returns its result as structured content and as text; a write is
proposed, and waits for its person's confirmation (`confirm.py`).
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from pydantic import BaseModel, ValidationError

from verve.ai.guardrails.arguments import ArgumentVerdict, screen_arguments, text_fields
from verve.ai.guardrails.events import record_guardrail_event
from verve.ai.guardrails.guard import GuardResult, score_text
from verve.ai.guardrails.input import InputAction
from verve.ai.guardrails.schemas import (
    DETAIL_MAX,
    GuardrailChannel,
    GuardrailEventCreate,
    GuardrailSource,
)
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.ai.llm.structured import strict_schema, validation_detail
from verve.ai.llm.types import BudgetClass, Tier
from verve.ai.tools import REGISTRY
from verve.ai.tools.base import Effect, Scope, Tool, ToolContext, ToolResult
from verve.ai.tools.registry import call_tool
from verve.core.bulkhead import AiKind
from verve.core.db import transaction
from verve.core.security import Principal, Role
from verve.mcp import confirm
from verve.mcp.context import call_context, tool_context
from verve.mcp.errors import UnknownTool
from verve.mcp.protocol import ToolAnnotations, ToolDescriptor
from verve.mcp.results import data_result, failure_result
from verve.mcp.schemas import (
    ActionStatusArgs,
    McpActionReport,
    McpCallStatus,
    McpDeps,
    McpResult,
    McpToolCall,
)

# The one MCP-only tool: where a change waiting for the inbox stands.
GET_ACTION_STATUS: Final = "get_action_status"
GET_ACTION_STATUS_DESCRIPTION: Final = (
    "Return where a change you proposed through this connection stands, and its result once it "
    "was carried out."
)
# What a refused call's result says; the reasons stay in the guardrail event.
REFUSED_MESSAGE: Final = "Verve's safety checks refused this request."
REFUSED_CODE: Final = "refused"
INVALID_ARGS_CODE: Final = "invalid-args"
# What a denial's guardrail event says; the name asked for is the client's text, never kept.
DENIED_DETAIL: Final = "a tool outside the token's scopes or the person's role"
# Writes that take something away: a cancelled request, a decided approval.
DESTRUCTIVE: Final = frozenset({"cancel_leave_request", "decide_approval"})
# The tools that call a model, so a call holds a place of the AI bulkhead while it runs.
MODEL_BACKED: Final = frozenset({"search_policies", "ask_data"})
# The most windows of a call's free text the guard model scores.
GUARD_WINDOWS: Final = 4
GUARD_FLAGGED_DETAIL: Final = "the guard model scored the arguments' text at or above the threshold"
# Any id does for asking the registry what a role may use: it decides by role, and by whether
# there is an employee record.
_SAMPLE_ID: Final = uuid.UUID(int=0)


@dataclass(frozen=True, slots=True)
class ScopeInfo:
    """A scope in words, as Settings shows it.

    Attributes:
        label: Its name.
        description: What it lets a client do.
    """

    label: str
    description: str


SCOPES: Final = {
    Scope.HR_READ: ScopeInfo(
        "Read HR data",
        "Your profile, team, leave, attendance, approvals, goals, reviews and announcements.",
    ),
    Scope.HR_WRITE: ScopeInfo(
        "Make HR changes (you confirm each one)",
        "Request or cancel leave, correct attendance and decide approvals; each change waits "
        "for your confirmation.",
    ),
    Scope.PAY_READ_SELF: ScopeInfo("Read your own payslips", "Your payslips and their lines."),
    Scope.KNOWLEDGE_READ: ScopeInfo("Search policies", "Search the company policies you may read."),
    Scope.RECRUITING_READ: ScopeInfo(
        "Read recruiting data",
        "Job openings, pipelines, screenings and your interviews, as your role allows.",
    ),
    Scope.ANALYTICS_READ: ScopeInfo(
        "Ask analytics questions", "Questions about counts, trends and rates, and dashboards."
    ),
}


def visible_tools(principal: Principal, scopes: frozenset[Scope]) -> list[Tool]:
    """Return the registry's tools a token may call, in the registry's order.

    Args:
        principal: The token's person, with their current role.
        scopes: The token's scopes.

    Returns:
        The tools the person may use whose scope the token holds.
    """
    return [tool for tool in REGISTRY.for_principal(principal) if tool.scope in scopes]


def sees_action_status(principal: Principal, scopes: frozenset[Scope]) -> bool:
    """Whether a token sees `get_action_status`: it may make changes, so it may ask about them."""
    return Scope.HR_WRITE in scopes and any(
        tool.effect is Effect.WRITE for tool in visible_tools(principal, scopes)
    )


def visible_names(principal: Principal, scopes: frozenset[Scope]) -> list[str]:
    """Return the names of every tool a token sees, `get_action_status` last."""
    names = [tool.name for tool in visible_tools(principal, scopes)]
    return [*names, GET_ACTION_STATUS] if sees_action_status(principal, scopes) else names


def tools_of_scope(role: Role, scope: Scope) -> list[str]:
    """Return the tools a scope opens to a role, by name, in the registry's order.

    A person of the role is assumed to have an employee record, as every person who signs in to
    Verve's web app has; `get_action_status` comes with `hr.write`.
    """
    principal = _sample(role)
    return visible_names(principal, frozenset({scope}))


def describe(tool: Tool) -> ToolDescriptor:
    """Return a tool's descriptor for `tools/list`.

    The description and the argument schema are the registry's own, exactly as the assistant's
    specialists see them. A read's output schema is its result model's; a write's is the report
    of the change it proposes.
    """
    writes = tool.effect is Effect.WRITE
    title = title_of(tool.name)
    return ToolDescriptor(
        name=tool.name,
        title=title,
        description=tool.description,
        input_schema=strict_schema(tool.args_model),
        output_schema=output_schema(McpActionReport if writes else tool.result_model),
        annotations=ToolAnnotations(
            title=title,
            read_only_hint=not writes,
            destructive_hint=(tool.name in DESTRUCTIVE) if writes else None,
            idempotent_hint=not writes,
            open_world_hint=False,
        ),
    )


def describe_action_status() -> ToolDescriptor:
    """Return `get_action_status`'s descriptor: a read of the caller's own change."""
    title = title_of(GET_ACTION_STATUS)
    return ToolDescriptor(
        name=GET_ACTION_STATUS,
        title=title,
        description=GET_ACTION_STATUS_DESCRIPTION,
        input_schema=strict_schema(ActionStatusArgs),
        output_schema=output_schema(McpActionReport),
        annotations=ToolAnnotations(
            title=title, read_only_hint=True, idempotent_hint=True, open_world_hint=False
        ),
    )


def descriptors(principal: Principal, scopes: frozenset[Scope]) -> list[ToolDescriptor]:
    """Return the descriptors of every tool a token sees, `get_action_status` last."""
    described = [describe(tool) for tool in visible_tools(principal, scopes)]
    if sees_action_status(principal, scopes):
        described.append(describe_action_status())
    return described


def title_of(name: str) -> str:
    """Return a tool's name in words: `team_calendar` is "Team calendar"."""
    return name.replace("_", " ").capitalize()


def output_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return the JSON schema a tool's structured content follows: its model, as serialized."""
    schema: dict[str, Any] = model.model_json_schema(mode="serialization")
    return schema


def _sample(role: Role) -> Principal:
    """Return a person of `role` with an employee record, to ask the registry what they may use."""
    return Principal(user_id=_SAMPLE_ID, employee_id=_SAMPLE_ID, role=role)


async def run_tool(
    deps: McpDeps, ctx: ToolContext, name: str, arguments: Mapping[str, Any]
) -> ToolResult:
    """Run a tool; a model-backed one holds a place of the AI bulkhead while it runs.

    Args:
        deps: The request's dependencies.
        ctx: What the tool runs with.
        name: The tool's name.
        arguments: Its arguments, as the client sent them.

    Returns:
        The tool's result.

    Raises:
        AiBusy: If a model-backed tool finds no free place in time.
    """
    if name in MODEL_BACKED:
        async with deps.bulkhead.slot(AiKind.MCP_TOOL):
            return await call_tool(ctx, name, arguments)
    return await call_tool(ctx, name, arguments)


async def call(  # noqa: PLR0911 - one return per way a call can go
    deps: McpDeps, request: McpToolCall
) -> McpResult:
    """Run one `tools/call`: visibility, screening, then a read or a write's proposal.

    Args:
        deps: The request's dependencies.
        request: The call.

    Returns:
        The result, with what the activity log records.

    Raises:
        UnknownTool: If the token may not see the tool (-32602, logged as `denied`).
        InvalidParams: If a confirmation's state does not verify.
    """
    verified = request.verified
    name = request.params.name
    if name == GET_ACTION_STATUS and sees_action_status(verified.principal, verified.scopes):
        return await confirm.get_action_status(deps, request)
    tool = _visible(verified.principal, verified.scopes, name)
    if tool is None:
        await _record_event(deps, request, GuardCheck.TOOL_SCOPE, GuardAction.BLOCK, DENIED_DETAIL)
        raise UnknownTool(name)
    arguments = request.params.arguments
    try:
        parsed = tool.args_model.model_validate(arguments)
    except ValidationError as invalid:
        return failure_result(validation_detail(invalid), error_code=INVALID_ARGS_CODE)
    retry = request.params.request_state is not None or request.params.input_responses is not None
    if tool.effect is Effect.WRITE and retry:
        # The arguments were screened when the change was proposed, and the state binds their
        # digest: a retry with other arguments is refused before anything is done.
        return await confirm.answer(deps, request, guard_flagged=False)
    verdict = screen_arguments(parsed)
    if verdict.action is InputAction.BLOCK:
        await _record_event(
            deps,
            request,
            GuardCheck.INPUT,
            GuardAction.BLOCK,
            _detail(verdict),
            source=GuardrailSource.HEURISTICS,
        )
        return failure_result(
            REFUSED_MESSAGE, error_code=REFUSED_CODE, status=McpCallStatus.REFUSED
        )
    flagged = verdict.action is InputAction.FLAG
    if flagged:
        await _record_event(
            deps,
            request,
            GuardCheck.INPUT,
            GuardAction.FLAG,
            _detail(verdict),
            source=GuardrailSource.HEURISTICS,
        )
    flagged = await _guard_flags(deps, request, parsed) or flagged
    context = call_context(verified, request_id=request.request_id, client_ip=request.client_ip)
    result = await run_tool(
        deps, tool_context(deps, context, run_id=request.call_id), name, arguments
    )
    if not result.ok:
        failure = result.error
        if failure is None:  # pragma: no cover - a failed result always says why
            return failure_result(REFUSED_MESSAGE, error_code=INVALID_ARGS_CODE)
        slug = failure.slug or failure.kind.value.replace("_", "-")
        return failure_result(failure.message, error_code=slug, guard_flagged=flagged)
    if result.proposal is not None:
        return await confirm.propose(deps, request, result.proposal, guard_flagged=flagged)
    return data_result(result.data, guard_flagged=flagged)


def _visible(principal: Principal, scopes: frozenset[Scope], name: str) -> Tool | None:
    """Return the named tool when the token may call it."""
    return next((tool for tool in visible_tools(principal, scopes) if tool.name == name), None)


async def _guard_flags(deps: McpDeps, request: McpToolCall, parsed: BaseModel) -> bool:
    """Score the call's free text with the guard model, when its tier is enabled.

    A score at or above the threshold records an `input` event and flags the call; it never
    refuses one on its own. With the tier disabled (as shipped), no model is asked.
    """
    result = await _guard_score(deps, parsed)
    if result is None or not result.flagged(deps.settings.guard_flag_threshold):
        return False
    await _record_event(
        deps,
        request,
        GuardCheck.INPUT,
        GuardAction.FLAG,
        GUARD_FLAGGED_DETAIL,
        source=GuardrailSource.MODEL,
        score=None if result.max_score is None else float(result.max_score),
    )
    return True


async def _guard_score(deps: McpDeps, parsed: BaseModel) -> GuardResult | None:
    """Return the guard model's score of the arguments' joined free text, if it was asked."""
    if not deps.gateway.tier_enabled(Tier.GUARD):
        return None
    text = "\n".join(value for _, value in text_fields(parsed))
    if not text:
        return None
    return await score_text(
        deps.gateway,
        text,
        threshold=deps.settings.guard_flag_threshold,
        budget_class=BudgetClass.INTERACTIVE,
        max_windows=GUARD_WINDOWS,
    )


def _detail(verdict: ArgumentVerdict) -> str:
    """Return a screen's reasons and the fields they were found in; never the fields' values."""
    reasons = "; ".join(verdict.reasons) or "screened"
    fields = ", ".join(verdict.fields)
    detail = f"{reasons} (in {fields})" if fields else reasons
    return detail[:DETAIL_MAX]


async def _record_event(  # noqa: PLR0913 - the call, then each field of the event
    deps: McpDeps,
    request: McpToolCall,
    check: GuardCheck,
    action: GuardAction,
    detail: str,
    *,
    source: GuardrailSource = GuardrailSource.RULES,
    score: float | None = None,
) -> None:
    """Record a guardrail event about the call, in a short transaction as its person.

    The insert policy lets a person write an event in their own name only; they cannot read it
    back.
    """
    verified = request.verified
    event = GuardrailEventCreate(
        channel=GuardrailChannel.MCP,
        check=check,
        action=action,
        source=source,
        score=score,
        detail=detail,
        user_id=verified.user_id,
        mcp_call_id=request.call_id,
        token_id=verified.token_id,
        request_id=request.request_id,
    )
    context = call_context(verified, request_id=request.request_id, client_ip=request.client_ip)
    async with transaction(deps.sessions, context) as session:
        await record_guardrail_event(session, event)
