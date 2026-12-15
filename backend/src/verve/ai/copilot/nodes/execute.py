"""Executing the approved actions, in their order, each exactly once.

`execute_action` (one transaction per action under the asker's agent context) returns the stored
result of an action already executed, so re-running this step after a crash repeats no work. Each
result is appended as `action.executed` before the step ends; its checkpoint follows.
"""

from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.schemas import RunEventType
from verve.ai.copilot.state import CopilotState, DecisionKind, StateUpdate
from verve.ai.tools import execute as executing
from verve.ai.tools.base import ActionResult, ProposedAction


async def execute(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Execute every approved action in ordinal order."""
    results: list[ActionResult] = []
    for proposal in sorted(state.proposals, key=lambda action: action.ordinal):
        decision = state.decisions.get(str(proposal.id))
        if decision is None or decision.decision is DecisionKind.REJECT:
            continue
        result = await _executed(run, proposal)
        await run.emit(
            RunEventType.ACTION_EXECUTED,
            {
                "action_id": result.action_id,
                "ok": result.ok,
                "code": result.code,
                "status": result.status,
                "link": result.link,
                "error": result.error,
            },
        )
        results.append(result)
    step.outcome = f"{sum(result.ok for result in results)} executed"
    return {"results": results}


async def _executed(run: RunHandle, proposal: ProposedAction) -> ActionResult:
    try:
        return await executing.execute_action(run.tools, proposal.id)
    except executing.ActionRefused:
        # Gate 8: only the asker's own approval executes an action.
        return ActionResult(
            action_id=proposal.id,
            tool=proposal.tool,
            ok=False,
            error="action-refused",
            detail="The action was not approved by the person who asked for it.",
        )
