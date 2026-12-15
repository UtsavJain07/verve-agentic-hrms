"""The approval gate: the run waits until the asker has decided on every proposal.

The node reads the decisions from the stored actions. While any is undecided it raises
`Interrupt` with the proposals' ids and nothing else, so re-running it on resume has no side
effect; once all are decided it records them and the run goes on to `execute` (some approved) or
to `confirm` (none). It is the only way into `execute`.
"""

import uuid
from collections.abc import Mapping, Sequence
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.models import ActionStatus, AgentActionRow
from verve.ai.copilot.runtime.base import Interrupt, RunHandle, StepRecord
from verve.ai.copilot.state import (
    CopilotState,
    Decision,
    DecisionKind,
    NodeName,
    StateUpdate,
)
from verve.core.context import system_context
from verve.core.db import transaction

READ_REASON: Final = "copilot-decisions"
# Executed and failed actions were approved before a crash: executing them again is a no-op.
APPROVED: Final = frozenset({ActionStatus.APPROVED, ActionStatus.EXECUTED, ActionStatus.FAILED})


async def approval_gate(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Wait for the decisions; record them once all are in."""
    ids = [proposal.id for proposal in state.proposals]
    sessions = run.tools.sessions
    decisions = await read_decisions(sessions, ids)
    if any(decisions.get(action_id) is None for action_id in ids):
        step.outcome = "waiting"
        raise Interrupt(ids)
    decided = {str(action_id): decision for action_id, decision in decisions.items() if decision}
    step.outcome = "decided"
    return {"decisions": decided}


async def read_decisions(
    sessions: async_sessionmaker[AsyncSession], action_ids: Sequence[uuid.UUID]
) -> Mapping[uuid.UUID, Decision | None]:
    """Return the asker's decision on each action; `None` for one still waiting."""
    async with transaction(sessions, system_context(READ_REASON)) as session:
        rows = (
            await session.scalars(select(AgentActionRow).where(AgentActionRow.id.in_(action_ids)))
        ).all()
    return {row.id: decision_of(row) for row in rows}


def decision_of(row: AgentActionRow) -> Decision | None:
    """Return a stored action's decision; `None` while it is still proposed."""
    if row.status is ActionStatus.PROPOSED:
        return None
    if row.status in APPROVED:
        kind = DecisionKind.EDIT if row.edited_args is not None else DecisionKind.APPROVE
        return Decision(decision=kind, args=row.edited_args, note=row.decision_note)
    return Decision(decision=DecisionKind.REJECT, note=row.decision_note)


def after_approval_gate(state: CopilotState) -> str:
    """Execute what was approved; with nothing approved, confirm that."""
    approved = any(d.decision is not DecisionKind.REJECT for d in state.decisions.values())
    return NodeName.EXECUTE if approved else NodeName.CONFIRM
