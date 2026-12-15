"""Declining a blocked message with one sentence that says what the asker can do instead."""

from typing import Final

from verve.ai.copilot.nodes.common import release_sentences
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.state import CopilotState, RunOutcome, StateUpdate

REFUSAL: Final = (
    "I can't help with that. You can ask me about your leave, attendance, pay, people, "
    "recruiting or the company's policies."
)


async def refuse_safely(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Release the refusal; the run ends `refused`."""
    del step  # no model call
    released = await release_sentences(run, state, [REFUSAL])
    return {"answer": [*state.answer, *released], "outcome": RunOutcome.REFUSED}
