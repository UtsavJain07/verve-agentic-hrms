"""Planning: the strong tier splits a question for several specialists into independent tasks.

At most 3 tasks are kept, numbered `t1` to `t3` in the plan's order; the others are recorded as
dropped. Each task then runs as its own fan-out branch (`Send`), the knowledge tasks on the
knowledge node. When no model can plan (quota, provider, budget), each routed specialist gets one
task with the question, which is what the planner is asked for anyway.
"""

from collections.abc import Sequence

from verve.ai.copilot.nodes.common import model_request
from verve.ai.copilot.nodes.route import send_task
from verve.ai.copilot.prompting import plan_prompt
from verve.ai.copilot.runtime.base import RunHandle, Send, StepRecord
from verve.ai.copilot.state import (
    INSTRUCTION_MAX,
    MAX_TASKS,
    CopilotState,
    NodeName,
    Plan,
    Route,
    StateUpdate,
    Task,
)
from verve.ai.llm.errors import GatewayError
from verve.ai.llm.types import Purpose, Tier


async def plan(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Plan the tasks; keep the first 3."""
    routed = state.route
    if routed is None:
        return {"plan": Plan()}
    request = model_request(
        state,
        run,
        node=NodeName.PLAN,
        purpose=Purpose.PLAN,
        tier=Tier.STRONG,
        prompt=plan_prompt(state, routed),
    )
    try:
        answer = await run.gateway.structured(request, Plan)
    except GatewayError:
        tasks = fallback_tasks(routed)
    else:
        step.add_call(request, answer.response)
        tasks = numbered(answer.value.tasks)
    step.outcome = f"{min(len(tasks), MAX_TASKS)} tasks"
    return {"plan": Plan(tasks=tasks[:MAX_TASKS]), "dropped_tasks": tasks[MAX_TASKS:]}


def numbered(tasks: Sequence[Task]) -> list[Task]:
    """Return the tasks numbered `t1`, `t2`, … in order, whatever ids the model gave them."""
    return [
        task.model_copy(update={"id": f"t{number}"}) for number, task in enumerate(tasks, start=1)
    ]


def fallback_tasks(routed: Route) -> list[Task]:
    """Return one task per routed specialist, each with the question."""
    question = routed.standalone_question[:INSTRUCTION_MAX]
    return [
        Task(id=f"t{number}", specialist=specialist, instruction=question)
        for number, specialist in enumerate(routed.specialists, start=1)
    ]


def after_plan(state: CopilotState) -> str | Sequence[Send]:
    """Fan out one branch per task; with no task, go straight to the answer."""
    tasks = state.plan.tasks if state.plan is not None else []
    if not tasks:
        return NodeName.SYNTHESIZE
    return [send_task(task) for task in tasks]
