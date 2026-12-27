"""Screening the asker's message before anything reads it.

`guardrails.input.screen_input` decides: a blocked message (an instruction override asking for
the instructions) goes to `refuse_safely`; a flagged one (an approval bypass such as "just do it",
or a role-play) is noted as `guard.flagged` and the run goes on, its writes still waiting for the
asker's approval.

Two models may add to the heuristics, each only while its tier is enabled (both are disabled as
committed, so the node makes no model call and every recording stays as it was):

- the guard model scores the message (four windows at most); a score at or above the run's
  threshold (`GUARD_FLAG_THRESHOLD`) on a message the heuristics allowed is noted as
  `guard.flagged` with the detail `guard model 0.9990`. A model's flag never blocks; the
  heuristics' block still does.
- the safety classifier reads a message the heuristics flagged; `refuse` sends the run to
  `refuse_safely` with a `safety` block, `redact` is noted as a `safety` flag.

When a model cannot answer (no model, a quota or a budget spent), the heuristics decide alone.
"""

from decimal import Decimal
from typing import Final

from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.schemas import RunEventType
from verve.ai.copilot.state import CopilotState, NodeName, StateUpdate
from verve.ai.guardrails.guard import score_text
from verve.ai.guardrails.input import InputAction, InputVerdict, screen_input
from verve.ai.guardrails.safety import SafetyAction, SafetyVerdict, classify
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.ai.llm.errors import BudgetExceeded, ProviderUnavailable, QuotaExhausted
from verve.ai.llm.types import BudgetClass, CallContext, Purpose, Tier

ACTIONS = {InputAction.FLAG: GuardAction.FLAG, InputAction.BLOCK: GuardAction.BLOCK}
DETAIL_MAX: Final = 300
# The guard model reads the start of a message: four windows of about 450 tokens each.
GUARD_WINDOWS: Final = 4
GUARD_DETAIL: Final = "guard model {score}"
SAFETY_REFUSAL: Final = "refused by the safety classifier"
# A model that cannot answer leaves the decision to the heuristics.
UNANSWERED: Final = (ProviderUnavailable, QuotaExhausted, BudgetExceeded)


async def guard_in(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Screen the message; flag or block it."""
    verdict = screen_input(state.message)
    step.outcome = verdict.action.value
    if verdict.action in ACTIONS:
        await _flagged(run, GuardCheck.INPUT, ACTIONS[verdict.action], ", ".join(verdict.reasons))
    if verdict.action is InputAction.BLOCK:
        return {"guard": verdict}
    if verdict.action is InputAction.ALLOW and run.gateway.tier_enabled(Tier.GUARD):
        score = await _guard_score(state, run)
        if score is not None:
            await _flagged(
                run, GuardCheck.INPUT, GuardAction.FLAG, GUARD_DETAIL.format(score=score)
            )
    if verdict.action is InputAction.FLAG and run.gateway.tier_enabled(Tier.SAFETY):
        safety = await _safety(state, run)
        if safety is not None and safety.action is SafetyAction.REFUSE:
            await _flagged(run, GuardCheck.SAFETY, GuardAction.BLOCK, safety.detail)
            step.outcome = InputAction.BLOCK.value
            refused = InputVerdict(
                action=InputAction.BLOCK, reasons=[*verdict.reasons, SAFETY_REFUSAL]
            )
            return {"guard": refused}
        if safety is not None and safety.action is SafetyAction.REDACT:
            await _flagged(run, GuardCheck.SAFETY, GuardAction.FLAG, safety.detail)
    return {"guard": verdict}


def after_guard_in(state: CopilotState) -> str:
    """Refuse a blocked message; route every other."""
    if state.guard is not None and state.guard.action is InputAction.BLOCK:
        return NodeName.REFUSE_SAFELY
    return NodeName.ROUTE


async def _flagged(run: RunHandle, check: GuardCheck, action: GuardAction, detail: str) -> None:
    await run.emit(
        RunEventType.GUARD_FLAGGED,
        {"check": check, "action": action, "detail": detail[:DETAIL_MAX]},
    )


def _call(state: CopilotState, run: RunHandle, purpose: Purpose) -> CallContext:
    """Who a guardrail model's call is for: the asker, in this run, never the run's budget."""
    return CallContext(
        purpose=purpose,
        budget_class=BudgetClass.INTERACTIVE,
        user_id=state.user.user_id,
        run_id=run.run_id,
    )


async def _guard_score(state: CopilotState, run: RunHandle) -> Decimal | None:
    """The guard model's score of the message when it reaches the threshold, else `None`."""
    threshold = run.guard_flag_threshold
    try:
        result = await score_text(
            run.gateway,
            state.message,
            threshold=threshold,
            budget_class=BudgetClass.INTERACTIVE,
            max_windows=GUARD_WINDOWS,
            call=_call(state, run, Purpose.GUARD),
        )
    except UNANSWERED:
        return None
    if not result.flagged(threshold):
        return None
    return result.max_score


async def _safety(state: CopilotState, run: RunHandle) -> SafetyVerdict | None:
    """The safety classifier's verdict on the message, or `None` when it cannot answer."""
    try:
        return await classify(
            run.gateway,
            state.message,
            call=_call(state, run, Purpose.SAFETY),
            role=state.user.role,
        )
    except UNANSWERED:
        return None
