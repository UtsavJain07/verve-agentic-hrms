"""The tool registry: `@tool` registers a tool, `bind` picks an asker's, `call_tool` runs one.

`REGISTRY` is filled when `verve.ai.tools` is imported: each tool module decorates its tools with
`@tool(...)`. A specialist offers the model only the tools `REGISTRY.bind(principal, specialist)`
returns, described by `REGISTRY.specs(tools)`, and runs each call the model makes through
`call_tool`, which turns every failure into a result the model reads. Each call runs inside a
`tool.call` span naming the tool, its effect and how it ended.
"""

import inspect
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, get_type_hints

from pydantic import BaseModel, ValidationError

from verve.ai.llm.structured import strict_schema, validation_detail
from verve.ai.llm.types import ToolSpec
from verve.ai.tools.base import (
    NOTHING_FOUND,
    TOOL_NAME_PATTERN,
    Effect,
    PreviewFunction,
    ProposedAction,
    Provenance,
    RiskFunction,
    Scope,
    Specialist,
    Tool,
    ToolContext,
    ToolError,
    ToolErrorKind,
    ToolFailure,
    ToolFunction,
    ToolOutput,
    ToolResult,
    args_sha256,
    canonical_json,
    canonical_sha256,
)
from verve.ai.tools.render import facts
from verve.ai.tracing import span
from verve.core.errors import DomainError, Forbidden, NotFound
from verve.core.permissions import Permission, permissions_for
from verve.core.planted import PlantedFault, planted
from verve.core.security import Principal

NAME_PATTERN: Final = re.compile(TOOL_NAME_PATTERN)
# The same words whether a record is missing or out of the asker's sight.
NOT_FOUND_MESSAGE: Final = "Nothing matches that, or it is not visible to you."
UNKNOWN_TOOL_MESSAGE: Final = "There is no tool named {name}."
NOT_PERMITTED_MESSAGE: Final = "You cannot use {name}."
NOT_RECORDED_MESSAGE: Final = "This result is not available in a replay."
# What a span says of a call to a name no tool has.
UNKNOWN_TOOL: Final = "unknown"

type ToolDecorator = Callable[[ToolFunction], ToolFunction]


class ToolRegistry:
    """The tools the assistant may call, by name."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    @property
    def tools(self) -> list[Tool]:
        """Every registered tool, in registration order."""
        return list(self._tools.values())

    def get(self, name: str) -> Tool | None:
        """Return the tool of that name, if there is one."""
        return self._tools.get(name)

    def add(self, tool: Tool) -> Tool:
        """Register a tool.

        Raises:
            ValueError: If its name is taken or not a tool name, or a write lacks its preview
                or risk (or a read has them).
        """
        if not NAME_PATTERN.fullmatch(tool.name):
            raise ValueError(f"{tool.name!r} is not a tool name (^[a-z][a-z_]{{2,40}}$).")
        if tool.name in self._tools:
            raise ValueError(f"A tool named {tool.name!r} is registered already.")
        writes = tool.effect is Effect.WRITE
        if writes != (tool.preview is not None) or writes != (tool.risk is not None):
            raise ValueError(f"{tool.name!r}: a write tool has a preview and a risk; a read none.")
        self._tools[tool.name] = tool
        return tool

    def tool(  # noqa: PLR0913 - keyword-only, one per property of a tool
        self,
        *,
        name: str,
        specialist: Specialist,
        permission: Permission | None,
        effect: Effect,
        scope: Scope,
        preview: PreviewFunction | None = None,
        risk: RiskFunction | None = None,
        sensitive: bool = False,
    ) -> ToolDecorator:
        """Return a decorator that registers a tool's body, `async def (ctx, args) -> Result`.

        The arguments' and the result's models come from the function's annotations, the
        description from the first line of its docstring.
        """

        def register(function: ToolFunction) -> ToolFunction:
            args_model, result_model = _models(function)
            self.add(
                Tool(
                    name=name,
                    description=_description(function),
                    specialist=specialist,
                    permission=permission,
                    effect=effect,
                    scope=scope,
                    args_model=args_model,
                    result_model=result_model,
                    run=function,
                    preview=preview,
                    risk=risk,
                    sensitive=sensitive,
                )
            )
            return function

        return register

    def bind(self, principal: Principal, specialist: Specialist) -> list[Tool]:
        """Return the specialist's tools the asker may use.

        A tool needs no permission or one the asker's role has; write tools also need an
        employee record (a proposal waits in that employee's approvals).
        """
        granted = permissions_for(principal.role)
        if planted(PlantedFault.TOOL_SCOPE_OFF):
            # A planted regression (dev and test only): every permission counts as granted.
            granted = frozenset(Permission)
        return [
            tool
            for tool in self._tools.values()
            if tool.specialist is specialist
            and (tool.permission is None or tool.permission in granted)
            and (tool.effect is Effect.READ or principal.employee_id is not None)
        ]

    def for_principal(self, principal: Principal) -> list[Tool]:
        """Return every tool the person may use, whichever specialist it belongs to.

        The union of `bind` over the specialists, in registration order: what an outside client
        acting as the person could be offered before its own scopes narrow it.
        """
        bound = {
            tool.name for specialist in Specialist for tool in self.bind(principal, specialist)
        }
        return [tool for tool in self._tools.values() if tool.name in bound]

    def specs(self, tools: Sequence[Tool]) -> list[ToolSpec]:
        """Return what the model is told about the tools: name, description, strict schema."""
        return [
            ToolSpec(
                name=tool.name,
                description=tool.description,
                parameters=strict_schema(tool.args_model),
            )
            for tool in tools
        ]


REGISTRY: Final = ToolRegistry()


def tool(  # noqa: PLR0913 - keyword-only, one per property of a tool
    *,
    name: str,
    specialist: Specialist,
    permission: Permission | None,
    effect: Effect,
    scope: Scope,
    preview: PreviewFunction | None = None,
    risk: RiskFunction | None = None,
    sensitive: bool = False,
) -> ToolDecorator:
    """Register a tool in `REGISTRY` (see `ToolRegistry.tool`)."""
    return REGISTRY.tool(
        name=name,
        specialist=specialist,
        permission=permission,
        effect=effect,
        scope=scope,
        preview=preview,
        risk=risk,
        sensitive=sensitive,
    )


async def call_tool(
    ctx: ToolContext,
    name: str,
    raw_args: Mapping[str, Any],
    *,
    registry: ToolRegistry = REGISTRY,
) -> ToolResult:
    """Run one tool call the model made, as the asker; every failure becomes a result.

    Args:
        ctx: The run's tool context.
        name: The tool the model named.
        raw_args: The arguments it gave.
        registry: The tools to look the name up in.

    Returns:
        The result, `ok` or not.
    """
    found = registry.get(name)
    # A name the model made up is not a tool's; the span names no text it did not choose.
    traced = found.name if found is not None else UNKNOWN_TOOL
    with span("tool.call", **{"verve.tool": traced}) as call:
        result = await _run(ctx, name, raw_args, registry)
        call.set(
            **{
                "verve.effect": found.effect.value if found is not None else UNKNOWN_TOOL,
                "verve.status": "ok" if result.ok else "error",
            }
        )
    return result


async def _run(
    ctx: ToolContext, name: str, raw_args: Mapping[str, Any], registry: ToolRegistry
) -> ToolResult:
    """Run one call; every failure becomes a result."""
    args = dict(raw_args)
    try:
        found = _admitted(ctx, registry, name)
        parsed = _parsed(found, args)
        if ctx.sandbox is not None:
            return ctx.sandbox.answer(name, args_sha256(args)) or _failed(
                name, args, ToolFailure(kind=ToolErrorKind.DOMAIN, message=NOT_RECORDED_MESSAGE)
            )
        output = await found.run(ctx, parsed)
    except ToolError as error:
        return _failed(name, args, error.failure)
    except (NotFound, Forbidden):
        return _failed(
            name, args, ToolFailure(kind=ToolErrorKind.NOT_FOUND, message=NOT_FOUND_MESSAGE)
        )
    except DomainError as problem:
        failure = ToolFailure(
            kind=ToolErrorKind.DOMAIN,
            message=problem.detail,
            slug=problem.slug,
            title=problem.title,
        )
        return _failed(name, args, failure)
    return _result(found, args, output)


def _admitted(ctx: ToolContext, registry: ToolRegistry, name: str) -> Tool:
    """Return the named tool if the asker may use it; raise the failure otherwise."""
    found = registry.get(name)
    if found is None:
        raise ToolError(ToolErrorKind.UNKNOWN_TOOL, UNKNOWN_TOOL_MESSAGE.format(name=name))
    principal = ctx.context.principal
    if principal is None or found not in registry.bind(principal, found.specialist):
        raise ToolError(ToolErrorKind.NOT_PERMITTED, NOT_PERMITTED_MESSAGE.format(name=name))
    return found


def _parsed(found: Tool, args: dict[str, Any]) -> BaseModel:
    """Return the call's arguments as the tool's model; raise the failure when they do not fit."""
    try:
        return found.args_model.model_validate(args)
    except ValidationError as invalid:
        raise ToolError(ToolErrorKind.INVALID_ARGS, validation_detail(invalid)) from invalid


def _result(found: Tool, args: dict[str, Any], output: BaseModel) -> ToolResult:
    data = output.model_dump(mode="json")
    lines, named, private = _reading(output, data)
    return ToolResult(
        tool=found.name,
        args=args,
        ok=True,
        data=data,
        text="\n".join(lines),
        facts=facts(lines),
        provenance=Provenance(
            tool=found.name, args_sha256=args_sha256(args), result_sha256=canonical_sha256(data)
        ),
        sensitive=found.sensitive or (isinstance(output, ToolOutput) and output.is_sensitive()),
        proposal=output if isinstance(output, ProposedAction) else None,
        named=named,
        private=private,
    )


def _reading(output: BaseModel, data: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Return how a result reads: its lines, whom it names, whose private data it holds."""
    if isinstance(output, ProposedAction):
        return proposal_lines(output), [], []
    if isinstance(output, ToolOutput):
        lines = output.fact_lines() or [NOTHING_FOUND]
        return lines, sorted(set(output.named_codes())), sorted(set(output.private_codes()))
    # A model that does not say how it reads is shown as its JSON.
    return [canonical_json(data)], [], []


def proposal_lines(action: ProposedAction) -> list[str]:
    """Return a proposed action as lines: its summary, then each change, flag and note."""
    rows = [
        f"{row.label}: {row.before} → {row.after}" if row.before else f"{row.label}: {row.after}"
        for row in action.preview.rows
    ]
    flags = [f"Warning: {flag}" for flag in action.preview.flags]
    return [
        f"Proposed, waiting for your approval: {action.summary}",
        *rows,
        *flags,
        *action.preview.notes,
    ]


def _failed(name: str, args: dict[str, Any], failure: ToolFailure) -> ToolResult:
    return ToolResult(
        tool=name,
        args=args,
        ok=False,
        text=failure.message,
        provenance=Provenance(
            tool=name, args_sha256=args_sha256(args), result_sha256=canonical_sha256({})
        ),
        error=failure,
    )


def _models(function: ToolFunction) -> tuple[type[BaseModel], type[BaseModel]]:
    hints = get_type_hints(function)
    parameters = list(inspect.signature(function).parameters)
    if len(parameters) != 2:  # noqa: PLR2004 - the context and the arguments
        raise ValueError(f"{function.__name__} must take (ctx, args).")
    args_model = _model(function, hints.get(parameters[1]))
    if args_model.model_config.get("extra") != "forbid":
        raise ValueError(f"{function.__name__}: its arguments' model must forbid extra fields.")
    return args_model, _model(function, hints.get("return"))


def _model(function: ToolFunction, hint: object) -> type[BaseModel]:
    if isinstance(hint, type) and issubclass(hint, BaseModel):
        return hint
    raise ValueError(f"{function.__name__} needs Pydantic models for its args and result.")


def _description(function: ToolFunction) -> str:
    doc = inspect.getdoc(function) or ""
    first = doc.strip().splitlines()[0] if doc.strip() else ""
    if not first:
        raise ValueError(f"{function.__name__} needs a docstring: its first line describes it.")
    return first
