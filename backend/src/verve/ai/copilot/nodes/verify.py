"""Verifying the answer: the gate's verdicts are collected, and the run ends or stages its writes.

The gate checked every sentence as it was written (support included, through the reranker, with
no chat call); this step reports how many sentences were withheld and sends a run with proposals
on to staging.
"""

from verve.ai.copilot.runtime.base import END, RunHandle, StepRecord
from verve.ai.copilot.state import CopilotState, NodeName, StateUpdate


async def verify(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Report the gate's verdicts; nothing changes."""
    del run  # no model call
    withheld = {verdict.sentence for verdict in state.verdicts if not verdict.ok}
    step.outcome = f"{len(withheld)} withheld" if withheld else "passed"
    return {}


def after_verify(state: CopilotState) -> str:
    """Stage the proposals, if any; otherwise the run is done."""
    return NodeName.STAGE_PROPOSALS if state.proposals else END
