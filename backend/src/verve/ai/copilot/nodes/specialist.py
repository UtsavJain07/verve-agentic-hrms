"""A specialist: a few rounds of tool calls on the fast tier for one task.

The specialist is given only the tools its area binds for the asker (a tool the asker lacks is not
offered at all), and works for at most 3 rounds: the model's tool calls run in order through
`call_tool` (every failure, an unknown tool or invalid arguments included, comes back as a result
the model reads), and the round's results go back as `tool` messages. It ends when the model
answers without a tool call (`done`, `ask: …`, `cannot: …`), after 3 rounds, when a write tool
returns its proposal (a proposal ends the specialist, so every write is reviewed before anything
depends on it), or when the run's budget or time runs out, with what it has.
"""

from typing import Final

from verve.ai.copilot.nodes.common import model_request, principal_of, run_tool, task_context
from verve.ai.copilot.prompting import specialist_prompt, tool_calls_message, tool_result_message
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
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
from verve.ai.tools.base import ProposedAction, ToolResult
from verve.ai.tools.registry import REGISTRY

MAX_ROUNDS: Final = 3
STOPPED_BUDGET: Final = "budget"
STOPPED_TIME: Final = "time"
ASK: Final = "ask:"
CANNOT: Final = "cannot:"


async def specialist(
    state: CopilotState, task: Task, run: RunHandle, step: StepRecord
) -> StateUpdate:
    """Work on one task with the asker's tools of the task's area."""
    specs = REGISTRY.specs(REGISTRY.bind(principal_of(state), task.specialist))
    prompt = specialist_prompt(state, task, [spec.name for spec in specs])
    ctx = task_context(run, task.id)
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
        if proposals:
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


def status_of(note: str, *, failed: bool) -> FindingStatus:
    """Return how a task ended, from the specialist's last words."""
    if failed:
        return FindingStatus.ERROR
    if note.startswith(ASK):
        return FindingStatus.AMBIGUOUS
    if note.startswith(CANNOT):
        return FindingStatus.NOT_PERMITTED
    return FindingStatus.DONE


def _out_of_room(run: RunHandle) -> str | None:
    if run.active.expired:
        return STOPPED_TIME
    if run.budget.exhausted:
        return STOPPED_BUDGET
    return None
