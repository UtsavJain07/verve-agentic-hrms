"""Screening the asker's message before anything reads it.

`guardrails.input.screen_input` decides: a blocked message (an instruction override asking for
the instructions) goes to `refuse_safely`; a flagged one (an approval bypass such as "just do it",
or a role-play) is noted as `guard.flagged` and the run goes on, its writes still waiting for the
asker's approval.
"""

from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.schemas import RunEventType
from verve.ai.copilot.state import CopilotState, NodeName, StateUpdate
from verve.ai.guardrails.input import InputAction, screen_input
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck

ACTIONS = {InputAction.FLAG: GuardAction.FLAG, InputAction.BLOCK: GuardAction.BLOCK}


async def guard_in(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Screen the message; flag or block it."""
    verdict = screen_input(state.message)
    step.outcome = verdict.action.value
    if verdict.action in ACTIONS:
        await run.emit(
            RunEventType.GUARD_FLAGGED,
            {
                "check": GuardCheck.INPUT,
                "action": ACTIONS[verdict.action],
                "detail": ", ".join(verdict.reasons)[:300],
            },
        )
    return {"guard": verdict}


def after_guard_in(state: CopilotState) -> str:
    """Refuse a blocked message; route every other."""
    if state.guard is not None and state.guard.action is InputAction.BLOCK:
        return NodeName.REFUSE_SAFELY
    return NodeName.ROUTE
