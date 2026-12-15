"""Answering without tools: greetings, thanks and questions about the assistant itself.

The fast tier streams one short answer through the answer gate, which has no source to cite, so
a sentence stating a number or a person's name is withheld like any other.
"""

from verve.ai.copilot.degraded import page_name
from verve.ai.copilot.gate import AnswerGate
from verve.ai.copilot.nodes.common import model_request
from verve.ai.copilot.nodes.synthesize import run_checker
from verve.ai.copilot.prompting import direct_prompt
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.state import CopilotState, NodeName, RunOutcome, StateUpdate
from verve.ai.llm.types import LLMRequest, Purpose, Tier


async def respond_direct(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Stream the direct answer through the gate."""
    intent = state.route.intent if state.route is not None else "greeting"

    def request_for(released: object, feedback: object) -> LLMRequest:
        del released, feedback  # a direct answer has nothing to continue from
        return model_request(
            state,
            run,
            node=NodeName.RESPOND_DIRECT,
            purpose=Purpose.ANSWER,
            tier=Tier.FAST,
            prompt=direct_prompt(state, intent),
        )

    checker = await run_checker(state, run, [])
    gate = AnswerGate(
        run, step, checker, start=len(state.answer), page=page_name([]), may_regenerate=False
    )
    result = await gate.answer(request_for)
    return {
        "answer": [*state.answer, *result.released],
        "verdicts": [*state.verdicts, *result.verdicts],
        "outcome": RunOutcome.ANSWERED,
    }
