"""Confirming what happened, from templates: no model, numbers only from the results.

"LV-0042 is waiting for Arjun Mehta's approval." for a created record that waits for someone;
"<code> is waiting for approval." when it waits for a group; "<code> is <status>." otherwise; a
failed action says why in the domain's own words; with nothing approved, "Nothing was submitted."
"""

from typing import Final

from verve.ai.copilot.nodes.common import release_sentences
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.state import CopilotState, RunOutcome, StateUpdate
from verve.ai.tools.base import ActionResult

NOTHING_SUBMITTED: Final = "Nothing was submitted."
PENDING: Final = "pending"


async def confirm(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Release one sentence per executed action, or say that nothing was submitted."""
    if not state.results:
        texts = [NOTHING_SUBMITTED]
        outcome = RunOutcome.REJECTED
    else:
        summaries = {str(proposal.id): proposal.summary for proposal in state.proposals}
        texts = [
            confirmation(result, summaries.get(str(result.action_id), ""))
            for result in state.results
        ]
        outcome = RunOutcome.EXECUTED if any(r.ok for r in state.results) else RunOutcome.ANSWERED
    step.outcome = outcome.value
    released = await release_sentences(run, state, texts)
    return {"answer": [*state.answer, *released], "outcome": outcome}


def confirmation(result: ActionResult, summary: str) -> str:
    """Return the sentence that confirms one action's result."""
    if not result.ok:
        what = summary or "The action"
        detail = result.detail or "it could not be carried out"
        return f"{what} was not submitted: {detail.rstrip('.')}."
    if result.code is None:
        return f"{summary or 'The action'} is done."
    if result.approver:
        return f"{result.code} is waiting for {result.approver}'s approval."
    if result.status in (None, PENDING):
        return f"{result.code} is waiting for approval."
    return f"{result.code} is {result.status}."
