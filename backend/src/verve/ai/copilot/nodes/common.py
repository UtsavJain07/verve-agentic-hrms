"""Helpers several nodes share.

The asker as a principal, model requests, tool calls with their events, and template sentences
released without a model.
"""

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Any, Final

from verve.ai.copilot import budgets
from verve.ai.copilot.runtime.base import RunHandle
from verve.ai.copilot.schemas import RunEventType
from verve.ai.copilot.state import CopilotState, NodeName, ReleasedSentence
from verve.ai.llm.types import (
    BudgetClass,
    CallContext,
    LLMRequest,
    Message,
    PromptRef,
    Purpose,
    Tier,
    ToolSpec,
)
from verve.ai.tools.base import ToolContext, ToolResult
from verve.ai.tools.registry import call_tool
from verve.core.security import Principal

SUMMARY_MAX: Final = 300


def principal_of(state: CopilotState) -> Principal:
    """Return the asker as the tools and the registry see them."""
    return Principal(
        user_id=state.user.user_id, employee_id=state.user.employee_id, role=state.user.role
    )


def call_context(state: CopilotState, purpose: Purpose) -> CallContext:
    """Return who a call that is not a chat call is for, such as the reranker's support scores."""
    return CallContext(
        purpose=purpose,
        budget_class=BudgetClass.INTERACTIVE,
        user_id=state.user.user_id,
        run_id=state.run_id,
    )


def model_request(  # noqa: PLR0913 - keyword-only, one per part of a request
    state: CopilotState,
    run: RunHandle,
    *,
    node: NodeName,
    purpose: Purpose,
    tier: Tier,
    prompt: PromptRef,
    messages: Sequence[Message] = (),
    tools: Sequence[ToolSpec] = (),
) -> LLMRequest:
    """Return a node's chat request: capped for the route, on the run's budget and deadline."""
    route = state.route.route if state.route is not None else None
    return LLMRequest(
        purpose=purpose,
        tier=tier,
        prompt=prompt,
        messages=list(messages),
        tools=list(tools),
        max_output_tokens=budgets.output_cap(route, node),
        deadline=run.active.deadline(),
        budget_class=BudgetClass.INTERACTIVE,
        run_id=state.run_id,
        user_id=state.user.user_id,
        run_budget=run.budget,
    )


def task_context(run: RunHandle, task_id: str) -> ToolContext:
    """Return the run's tool context for one task, so its proposals get the task's ids."""
    return dataclasses.replace(run.tools, task_id=task_id)


async def run_tool(
    run: RunHandle, ctx: ToolContext, call_id: str, name: str, args: Mapping[str, Any]
) -> ToolResult:
    """Call a tool as the asker, with its `tool.called` and `tool.returned` events.

    Every failure comes back as a result, never as an exception (`call_tool`).
    """
    await run.emit(
        RunEventType.TOOL_CALLED,
        {"call_id": call_id, "task_id": ctx.task_id, "tool": name, "args": dict(args)},
    )
    started = run.active.spent_seconds
    result = await call_tool(ctx, name, args)
    returned: dict[str, Any] = {
        "call_id": call_id,
        "ok": result.ok,
        "summary": result.summary[:SUMMARY_MAX],
        "ms": round((run.active.spent_seconds - started) * 1000),
    }
    if result.error is not None:
        returned["error"] = result.error.kind.value
    await run.emit(RunEventType.TOOL_RETURNED, returned, sensitive=result.sensitive)
    return result


async def release_sentences(
    run: RunHandle, state: CopilotState, texts: Sequence[str], *, citations: Sequence[int] = ()
) -> list[ReleasedSentence]:
    """Release template sentences after the run's answer so far, as `answer.delta` events.

    Template sentences hold only what the run already has (codes, page names), so no check
    stands between them and the asker.
    """
    released = []
    for offset, text in enumerate(texts):
        sentence = ReleasedSentence(
            index=len(state.answer) + offset, text=text, citations=list(citations)
        )
        await run.emit(
            RunEventType.ANSWER_DELTA,
            {"index": sentence.index, "text": sentence.text, "citations": sentence.citations},
        )
        released.append(sentence)
    return released


def budget_usage(run: RunHandle) -> dict[str, int]:
    """Return the run's limits and active time as they now stand, for the state's usage."""
    return {
        "active_ms": run.active.active_ms,
        "budget_calls": run.budget.max_calls,
        "budget_tokens": run.budget.max_tokens,
    }
