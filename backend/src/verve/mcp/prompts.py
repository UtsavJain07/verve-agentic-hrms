"""The prompts: ready-made requests a client offers its user, listed only with their scopes.

`draft_leave_request` (`hr.read`, `hr.write`), `summarise_team_attendance` (`hr.read`) and
`explain_my_payslip` (`pay.read.self`); each is one user message naming the tools to use. The
arguments are checked before the message is written (-32602 otherwise).
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from verve.ai.tools.base import Scope
from verve.mcp.errors import InvalidParams
from verve.mcp.protocol import (
    CacheScope,
    GetPromptParams,
    GetPromptResult,
    ListPromptsResult,
    PaginatedParams,
    PromptArgument,
    PromptDescriptor,
    PromptMessage,
    TextContent,
)
from verve.mcp.schemas import McpDeps, McpRequest

DRAFT_LEAVE_REQUEST: Final = "draft_leave_request"
SUMMARISE_TEAM_ATTENDANCE: Final = "summarise_team_attendance"
EXPLAIN_MY_PAYSLIP: Final = "explain_my_payslip"
LIST_TTL_MS: Final = 300_000
ARGUMENT_MAX: Final = 200
MONTH: Final = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
UNKNOWN_PROMPT: Final = "Unknown prompt: {name}"
NAME_ECHOED: Final = 120


@dataclass(frozen=True, slots=True)
class Prompt:
    """A prompt: what it is, the scopes it needs, and how its message is written.

    Attributes:
        descriptor: How `prompts/list` shows it.
        scopes: The scopes a token needs to see it.
        write: Turns its checked arguments into the user message.
    """

    descriptor: PromptDescriptor
    scopes: frozenset[Scope]
    write: Callable[[Mapping[str, str]], str]


def _draft_leave_request(arguments: Mapping[str, str]) -> str:
    kind = f" of type {arguments['leave_type']}" if arguments.get("leave_type") else ""
    reason = f" The reason: {arguments['reason']}." if arguments.get("reason") else ""
    return (
        f"Help me request leave{kind} for {arguments['dates']}.{reason} First check my balances "
        "with get_leave_balances and preview the request with preview_leave for those dates. "
        "Then call request_leave. Verve asks me to confirm the request before anything changes."
    )


def _summarise_team_attendance(arguments: Mapping[str, str]) -> str:
    month = arguments.get("month") or "this month"
    return (
        f"Summarise my team's attendance for {month}. Use team_board to see the team, and "
        "get_attendance_month for each person on it, then list the late days and absences."
    )


def _explain_my_payslip(arguments: Mapping[str, str]) -> str:
    month = arguments.get("month") or "the latest month"
    return (
        f"Explain my payslip for {month}. Find it with list_my_payslips, then walk me through "
        "its lines with explain_payslip."
    )


PROMPTS: Final = {
    DRAFT_LEAVE_REQUEST: Prompt(
        PromptDescriptor(
            name=DRAFT_LEAVE_REQUEST,
            title="Draft a leave request",
            description="Check your balance, preview the dates, then request leave.",
            arguments=[
                PromptArgument(
                    name="dates",
                    description="The days, such as 29-30 October 2026.",
                    required=True,
                ),
                PromptArgument(name="leave_type", description="The kind of leave, such as casual."),
                PromptArgument(name="reason", description="Why, in a few words."),
            ],
        ),
        frozenset({Scope.HR_READ, Scope.HR_WRITE}),
        _draft_leave_request,
    ),
    SUMMARISE_TEAM_ATTENDANCE: Prompt(
        PromptDescriptor(
            name=SUMMARISE_TEAM_ATTENDANCE,
            title="Summarise team attendance",
            description="Late days and absences in your team for a month.",
            arguments=[PromptArgument(name="month", description="The month, as YYYY-MM.")],
        ),
        frozenset({Scope.HR_READ}),
        _summarise_team_attendance,
    ),
    EXPLAIN_MY_PAYSLIP: Prompt(
        PromptDescriptor(
            name=EXPLAIN_MY_PAYSLIP,
            title="Explain my payslip",
            description="Walk through your payslip's lines for a month.",
            arguments=[PromptArgument(name="month", description="The month, as YYYY-MM.")],
        ),
        frozenset({Scope.PAY_READ_SELF}),
        _explain_my_payslip,
    ),
}


def visible_prompts(scopes: frozenset[Scope]) -> list[Prompt]:
    """Return the prompts a token's scopes allow, in a fixed order."""
    return [prompt for prompt in PROMPTS.values() if prompt.scopes <= scopes]


async def list_prompts(
    deps: McpDeps,  # noqa: ARG001 - every handler takes the same two
    request: McpRequest,
) -> ListPromptsResult:
    """Answer `prompts/list` with the prompts the token's scopes allow."""
    try:
        PaginatedParams.model_validate(request.params)
    except ValidationError:
        raise InvalidParams("The params do not fit the method.") from None
    return ListPromptsResult(
        prompts=[prompt.descriptor for prompt in visible_prompts(request.verified.scopes)],
        ttl_ms=LIST_TTL_MS,
        cache_scope=CacheScope.PRIVATE,
    )


async def get_prompt(
    deps: McpDeps,  # noqa: ARG001 - every handler takes the same two
    request: McpRequest,
) -> GetPromptResult:
    """Answer `prompts/get`, its arguments validated (-32602 otherwise).

    Raises:
        InvalidParams: If the prompt is unknown or outside the token's scopes, or an argument
            is missing, unknown, too long or not a month.
    """
    try:
        params = GetPromptParams.model_validate(request.params)
    except ValidationError:
        raise InvalidParams("The params do not fit the method.") from None
    prompt = PROMPTS.get(params.name)
    if prompt is None or not prompt.scopes <= request.verified.scopes:
        raise InvalidParams(UNKNOWN_PROMPT.format(name=params.name[:NAME_ECHOED]))
    arguments = _checked(prompt, params.arguments)
    return GetPromptResult(
        description=prompt.descriptor.description,
        messages=[PromptMessage(role="user", content=TextContent(text=prompt.write(arguments)))],
    )


def _checked(prompt: Prompt, arguments: Mapping[str, str]) -> dict[str, str]:
    """Return the prompt's arguments, trimmed, once each is known, present when required and fit."""
    declared = {argument.name: argument for argument in prompt.descriptor.arguments}
    unknown = sorted(set(arguments) - set(declared))
    if unknown:
        raise InvalidParams(f"Unknown argument: {unknown[0][:NAME_ECHOED]}")
    checked: dict[str, str] = {}
    for name, argument in declared.items():
        value = " ".join(arguments.get(name, "").split())
        if not value:
            if argument.required:
                raise InvalidParams(f"Missing argument: {name}")
            continue
        if len(value) > ARGUMENT_MAX:
            raise InvalidParams(f"The argument {name} is longer than {ARGUMENT_MAX} characters.")
        if name == "month" and MONTH.fullmatch(value) is None:
            raise InvalidParams("The argument month is a month written as YYYY-MM.")
        checked[name] = value
    return checked
