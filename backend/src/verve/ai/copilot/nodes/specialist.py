"""A specialist: a few rounds of tool calls on the fast tier for one task.

The specialist is given only the tools its area binds for the asker (a tool the asker lacks is not
offered at all), and works for at most 3 rounds: the model's tool calls run in order through
`call_tool` (every failure, an unknown tool or invalid arguments included, comes back as a result
the model reads), and the round's results go back as `tool` messages. It ends when the model
answers without a tool call (`done`, `ask: …`, `cannot: …`), after 3 rounds, when a write tool
returns its proposal (a proposal ends the specialist, so every write is reviewed before anything
depends on it), when an analytics tool answers (its SQL call was the run's, so the answer is
written from its facts rather than asked again), or when the run's budget or time runs out, with
what it has.

On a route with the analytics specialist the run's budget is widened first (`ask_data` drafts its
SQL on the run's budget), and an analytics result that holds a chart is followed, right after its
`tool.returned`, by a `chart` event: the spec, the columns and the rows, as sensitive as the
result.
"""

import dataclasses
from typing import Any, Final

from verve.ai.copilot import budgets
from verve.ai.copilot.nodes.common import model_request, principal_of, run_tool, task_context
from verve.ai.copilot.prompting import specialist_prompt, tool_calls_message, tool_result_message
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.schemas import CHART_ROWS_MAX, RunEventType
from verve.ai.copilot.state import (
    NOTE_MAX,
    CopilotState,
    Finding,
    FindingStatus,
    NodeName,
    StateUpdate,
    Task,
)
from verve.ai.llm.errors import BudgetExceeded, DeadlineExceeded, GatewayError
from verve.ai.llm.types import Message, Purpose, Tier
from verve.ai.tools.base import (
    ProposedAction,
    Specialist,
    ToolContext,
    ToolErrorKind,
    ToolResult,
)
from verve.ai.tools.registry import REGISTRY

MAX_ROUNDS: Final = 3
STOPPED_BUDGET: Final = "budget"
STOPPED_TIME: Final = "time"
ASK: Final = "ask:"
CANNOT: Final = "cannot:"
# The fields of an analytics result a `chart` event carries.
CHART_FIELDS: Final = ("question", "sql", "chart", "columns", "row_count")
TABLE: Final = "table"


async def specialist(
    state: CopilotState, task: Task, run: RunHandle, step: StepRecord
) -> StateUpdate:
    """Work on one task with the asker's tools of the task's area."""
    specs = REGISTRY.specs(REGISTRY.bind(principal_of(state), task.specialist))
    prompt = specialist_prompt(state, task, [spec.name for spec in specs])
    ctx = _context(state, run, task)
    messages: list[Message] = []
    results: list[ToolResult] = []
    proposals: list[ProposedAction] = []
    note, stopped, failed = "", None, False
    for number in range(1, MAX_ROUNDS + 1):
        stopped = _out_of_room(run)
        if stopped is not None:
            break
        request = model_request(
            state,
            run,
            node=NodeName.SPECIALIST,
            purpose=Purpose.SPECIALIST,
            tier=Tier.FAST,
            prompt=prompt,
            messages=messages,
            tools=specs,
        )
        try:
            response = await run.gateway.complete(request)
        except BudgetExceeded:
            stopped = STOPPED_BUDGET
            break
        except DeadlineExceeded:
            stopped = STOPPED_TIME
            break
        except GatewayError as error:
            note, failed = f"error: {type(error).__name__}", True
            break
        step.add_call(request, response)
        if not response.tool_calls:
            note = response.text.strip()
            break
        messages.append(tool_calls_message(response.text, response.tool_calls))
        for call in response.tool_calls:
            result = await run_tool(run, ctx, f"{task.id}.{number}.{call.id}", call.name, call.args)
            results.append(result)
            messages.append(tool_result_message(call.id, result))
            if result.proposal is not None:
                proposals.append(result.proposal)
            chart = chart_event(task.id, result)
            if chart is not None:
                await run.emit(RunEventType.CHART, chart, sensitive=result.sensitive)
        if proposals or any(_answered_by_analytics(result) for result in results):
            break
    finding = Finding(
        task_id=task.id,
        specialist=task.specialist,
        tool_results=results,
        note=note[:NOTE_MAX],
        proposals=proposals,
        status=status_of(note, failed=failed),
        stopped=stopped,
    )
    step.outcome = finding.status.value
    return {"findings": [finding]}


def chart_event(task_id: str, result: ToolResult) -> dict[str, Any] | None:
    """Return the `chart` event of an analytics result that holds a chart; `None` otherwise.

    The event carries the result's rows, at most 200. When the result holds fewer rows than the
    statement returned, the chart would draw part of the answer, so it becomes a table that says
    so.
    """
    if not _is_analytics(result) or not result.ok or "chart" not in result.data:
        return None
    event = {name: result.data[name] for name in CHART_FIELDS}
    rows = list(result.data.get("rows", []))[:CHART_ROWS_MAX]
    if len(rows) < event["row_count"] and event["chart"].get("type") != TABLE:
        reason = f"The chart shows the first {len(rows)} of {event['row_count']} rows as a table."
        event["chart"] = {**event["chart"], "type": TABLE, "fallback_reason": reason}
    return {"task_id": task_id, **event, "rows": rows}


def status_of(note: str, *, failed: bool) -> FindingStatus:
    """Return how a task ended, from the specialist's last words."""
    if failed:
        return FindingStatus.ERROR
    if note.startswith(ASK):
        return FindingStatus.AMBIGUOUS
    if note.startswith(CANNOT):
        return FindingStatus.NOT_PERMITTED
    return FindingStatus.DONE


def _context(state: CopilotState, run: RunHandle, task: Task) -> ToolContext:
    """Return the task's tool context, on the run's budget; widen it first for analytics."""
    route = state.route
    if route is not None and Specialist.ANALYTICS in route.specialists:
        budgets.widen_for_analytics(run.budget, route.route)
    return dataclasses.replace(task_context(run, task.id), run_budget=run.budget)


def _is_analytics(result: ToolResult) -> bool:
    found = REGISTRY.get(result.tool)
    return found is not None and found.specialist is Specialist.ANALYTICS


def _answered_by_analytics(result: ToolResult) -> bool:
    """Whether an analytics tool answered: with data, or with a failure after its SQL calls."""
    failed_in_domain = result.error is not None and result.error.kind is ToolErrorKind.DOMAIN
    return _is_analytics(result) and (result.ok or failed_in_domain)


def _out_of_room(run: RunHandle) -> str | None:
    if run.active.expired:
        return STOPPED_TIME
    if run.budget.exhausted:
        return STOPPED_BUDGET
    return None
