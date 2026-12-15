"""Staging the proposals: each becomes an agent action with its approval, once.

`actions.stage_actions` stores the actions and opens their approvals as the system, idempotently
(a re-run after a crash changes nothing). A replay's sandbox run never stages anything: it ends
with its proposals shown as not executable.
"""

from typing import Final

from verve.ai.copilot import actions
from verve.ai.copilot.nodes.common import release_sentences
from verve.ai.copilot.runtime.base import END, RunHandle, StepRecord
from verve.ai.copilot.state import CopilotState, NodeName, RunOutcome, StateUpdate
from verve.core.context import system_context
from verve.core.db import transaction

STAGE_REASON: Final = "copilot-stage"
SANDBOX_SENTENCE: Final = "This is a replay, so the prepared action is not executable here."


async def stage_proposals(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Store the proposals as actions waiting for the asker, or end a replay."""
    if state.sandbox:
        step.outcome = "sandbox"
        released = await release_sentences(run, state, [SANDBOX_SENTENCE])
        return {"answer": [*state.answer, *released], "outcome": RunOutcome.ANSWERED}
    sessions = run.tools.sessions
    async with transaction(sessions, system_context(STAGE_REASON)) as session:
        staged = await actions.stage_actions(session, run, state.proposals)
    step.outcome = f"{len(staged)} staged"
    return {}


def after_stage_proposals(state: CopilotState) -> str:
    """Wait for the asker's decisions; a replay ends here."""
    return END if state.sandbox else NodeName.APPROVAL_GATE
