"""Routing: the fast tier reads the compact state and answers with a `Route`.

The answer is tidied so the graph can trust it: a direct answer names no specialist, a single
route has exactly one (the knowledge specialist when the model named none), and several make a
plan. The run's budget then narrows to the route's (§ budgets). When no model can answer (quota,
provider, budget), the run goes on in degraded mode, with no exception.
"""

from collections.abc import Sequence

from verve.ai.copilot import budgets
from verve.ai.copilot.nodes.common import model_request
from verve.ai.copilot.prompting import route_prompt
from verve.ai.copilot.runtime.base import RunHandle, Send, StepRecord
from verve.ai.copilot.state import (
    CopilotState,
    DegradedReason,
    NodeName,
    Route,
    RouteKind,
    StateUpdate,
    Task,
)
from verve.ai.llm.errors import BudgetExceeded, ProviderUnavailable, QuotaExhausted
from verve.ai.llm.types import Purpose, Tier
from verve.ai.tools.base import Specialist

FIRST_TASK = "t1"


async def route(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Route the question, or note why no model could."""
    request = model_request(
        state,
        run,
        node=NodeName.ROUTE,
        purpose=Purpose.ROUTE,
        tier=Tier.FAST,
        prompt=route_prompt(state),
    )
    try:
        answer = await run.gateway.structured(request, Route)
    except QuotaExhausted:
        return _degraded(step, DegradedReason.QUOTA_EXHAUSTED)
    except BudgetExceeded:
        return _degraded(step, DegradedReason.BUDGET_EXCEEDED)
    except ProviderUnavailable:
        return _degraded(step, DegradedReason.PROVIDER_UNAVAILABLE)
    if answer.cached:
        step.cached = True
    else:
        step.add_call(request, answer.response)
    decided = tidied(answer.value)
    step.outcome = decided.route.value
    budgets.narrow(run.budget, decided.route)
    return {"route": decided}


def tidied(decided: Route) -> Route:
    """Return the route with its kind and its specialists in agreement."""
    specialists = list(dict.fromkeys(decided.specialists))
    if decided.route is RouteKind.DIRECT:
        return decided.model_copy(update={"specialists": [], "needs_plan": False})
    if not specialists:
        specialists = [Specialist.KNOWLEDGE]
    kind = RouteKind.SINGLE if len(specialists) == 1 else RouteKind.MULTI
    return decided.model_copy(
        update={"route": kind, "specialists": specialists, "needs_plan": kind is RouteKind.MULTI}
    )


def after_route(state: CopilotState) -> str | Sequence[Send]:
    """Answer directly, send the one task, plan several, or go on degraded."""
    decided = state.route
    if state.degraded is not None or decided is None:
        return NodeName.DEGRADED
    if decided.route is RouteKind.DIRECT:
        return NodeName.RESPOND_DIRECT
    if decided.route is RouteKind.MULTI:
        return NodeName.PLAN
    task = Task(
        id=FIRST_TASK,
        specialist=decided.specialists[0],
        instruction=decided.standalone_question,
    )
    return [send_task(task)]


def send_task(task: Task) -> Send:
    """Return the fan-out of one task: the knowledge specialist's node or the specialists'."""
    node = NodeName.KNOWLEDGE if task.specialist is Specialist.KNOWLEDGE else NodeName.SPECIALIST
    return Send(node, task)


def _degraded(step: StepRecord, reason: DegradedReason) -> StateUpdate:
    step.outcome = NodeName.DEGRADED.value
    return {"degraded": reason}
