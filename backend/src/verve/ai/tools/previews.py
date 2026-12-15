"""Previews of proposed actions: what an action would change, computed without changing it.

Each write tool has a preview function (its dry run) and a risk function (read from the
preview). `propose` turns a write tool's arguments into a `ProposedAction`; `recompute` runs it
again when the asker decides, so a decision always meets the data as it is now.

A flag that would stop the action starts with "Blocked: "; the card shows it as is, the risk
rises to medium, and an edit whose new preview is blocked is refused (`recompute(...,
strict=True)`).
"""

from collections.abc import Mapping
from typing import Any, Final

from pydantic import BaseModel, ValidationError

from verve.ai.llm.structured import validation_detail
from verve.ai.tools.base import (
    SUMMARY_MAX,
    ActionPreview,
    Effect,
    ProposedAction,
    Tool,
    ToolContext,
    ToolError,
    ToolErrorKind,
    proposal_id,
)
from verve.ai.tools.registry import NOT_FOUND_MESSAGE, REGISTRY, ToolRegistry
from verve.core.errors import DomainError, Forbidden, NotFound

BLOCKED_PREFIX: Final = "Blocked: "
# A task proposes at most one action: a proposal ends its specialist.
ACTION_NUMBER: Final = 1


def blocked(reason: str) -> str:
    """Return the flag of a problem that would stop the action."""
    return f"{BLOCKED_PREFIX}{reason}"


def blocking_flags(preview: ActionPreview) -> list[str]:
    """Return the flags of a preview that would stop its action."""
    return [flag for flag in preview.flags if flag.startswith(BLOCKED_PREFIX)]


async def propose(
    ctx: ToolContext, tool: str, args: BaseModel, *, registry: ToolRegistry = REGISTRY
) -> ProposedAction:
    """Return the action a write tool proposes for its arguments, with its fresh preview.

    The action's id comes from the run, the task and its number in the task, so proposing the
    same action again in a re-run step gives the same id. The ordinal is 1; whoever stages a
    run's proposals numbers them across tasks.

    Raises:
        ToolError: `unknown_tool` if `tool` is not a registered write tool.
        DomainError: What the preview's reads raise (a missing record, say).
    """
    found = _write_tool(registry, tool)
    preview_of, risk_of = found.preview, found.risk
    if preview_of is None or risk_of is None:  # pragma: no cover - the registry refuses these
        raise ToolError(ToolErrorKind.UNKNOWN_TOOL, f"{tool} proposes nothing.")
    preview = await preview_of(ctx, args)
    return ProposedAction(
        id=proposal_id(ctx.run_id, ctx.task_id, ACTION_NUMBER),
        ordinal=ACTION_NUMBER,
        task_id=ctx.task_id,
        tool=tool,
        args=args.model_dump(mode="json"),
        preview=preview,
        preview_sha256=preview.sha256,
        risk=risk_of(preview),
        summary=preview.title[:SUMMARY_MAX],
    )


async def recompute(
    ctx: ToolContext,
    tool: str,
    args: Mapping[str, Any],
    *,
    strict: bool = False,
    registry: ToolRegistry = REGISTRY,
) -> ProposedAction:
    """Compute a write tool's preview again, for its arguments as they are now.

    The arguments are validated with the tool's model and the asker's permission first, as a
    call of the tool would be. The action returned carries this context's id, ordinal and task:
    a caller deciding on a stored action keeps the stored ones and takes the fresh `args`,
    `preview`, `preview_sha256`, `risk` and `summary`.

    Args:
        ctx: The asker's tool context.
        tool: The write tool.
        args: The arguments (edited ones, for an edit).
        strict: Refuse a preview with a blocking flag, as an edit must be (an approval of the
            unchanged action instead shows the flag and fails when it is executed).
        registry: The tools to look the name up in.

    Returns:
        The action with its fresh preview, digest and risk.

    Raises:
        ToolError: `unknown_tool`, `not_permitted`, `invalid_args` (the arguments do not fit,
            or with `strict` the preview is blocked), `not_found` (a record the arguments name
            is missing or hidden) or `domain` (another problem, with its slug).
    """
    found = _write_tool(registry, tool)
    principal = ctx.principal
    if found not in registry.bind(principal, found.specialist):
        raise ToolError(ToolErrorKind.NOT_PERMITTED, f"You cannot use {tool}.")
    try:
        parsed = found.args_model.model_validate(dict(args))
    except ValidationError as invalid:
        raise ToolError(ToolErrorKind.INVALID_ARGS, validation_detail(invalid)) from invalid
    try:
        action = await propose(ctx, tool, parsed, registry=registry)
    except (NotFound, Forbidden) as hidden:
        raise ToolError(ToolErrorKind.NOT_FOUND, NOT_FOUND_MESSAGE) from hidden
    except DomainError as problem:
        raise ToolError(
            ToolErrorKind.DOMAIN, problem.detail, slug=problem.slug, title=problem.title
        ) from problem
    stops = blocking_flags(action.preview)
    if strict and stops:
        raise ToolError(
            ToolErrorKind.INVALID_ARGS,
            " ".join(flag.removeprefix(BLOCKED_PREFIX) for flag in stops),
        )
    return action


def _write_tool(registry: ToolRegistry, tool: str) -> Tool:
    found = registry.get(tool)
    if found is None or found.effect is not Effect.WRITE:
        raise ToolError(ToolErrorKind.UNKNOWN_TOOL, f"There is no write tool named {tool}.")
    return found
