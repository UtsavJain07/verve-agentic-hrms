"""The inbox's side of the assistant's proposed actions: their approvals, decided by the asker.

An action the assistant proposes opens an approval in its asker's own inbox (`ApprovalKind.
AGENT_ACTION`, rule `requester`): the asker, and nobody else, approves or rejects it there or on
the chat's card. `settle_agent_action` records an inbox decision on the action's row; once none
of the run's actions is still proposed, the run is queued to go on. It reads and writes the rows
only (`verve.ai.copilot.models`): the checks that need the assistant itself (recomputing the
preview, expiring an overdue proposal on the spot) are its `AgentActionChecks`, which the API
hands to the decision so they run, each in a transaction of its own, before anything is locked.
"""

import uuid
from typing import Annotated, Any, Protocol, runtime_checkable

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.models import (
    ActionStatus,
    AgentActionRow,
    AgentRunRow,
    DecisionChannel,
    RunStatus,
    requeue_run,
)
from verve.core.db import session_clock
from verve.core.errors import NotFound
from verve.core.security import Principal
from verve.modules.approvals.errors import ApprovalDecided
from verve.modules.approvals.models import Approval
from verve.modules.audit import service as audit


@runtime_checkable
class AgentActionChecks(Protocol):
    """What the assistant checks before an inbox decision on one of its proposals."""

    async def before_inbox_decision(
        self, principal: Principal, action_id: uuid.UUID, *, approved: bool
    ) -> None:
        """Check a proposal before the asker's inbox decision is taken.

        An overdue proposal is expired on the spot, and a preview that no longer matches the
        data is stored anew and sent to the chat's card; each is committed on its own, then
        answered with its problem. Nothing happens when the decision may go ahead.

        Raises:
            ApprovalDecided: If the proposal expired.
            PreviewChanged: If its preview changed.
        """


def get_agent_action_checks(request: Request) -> AgentActionChecks | None:
    """FastAPI dependency returning the assistant's checks, when the API runs the assistant."""
    copilot = getattr(request.app.state, "copilot", None)
    return copilot if isinstance(copilot, AgentActionChecks) else None


AgentActionChecksDep = Annotated[AgentActionChecks | None, Depends(get_agent_action_checks)]


async def lock_run_of(session: AsyncSession, action_id: uuid.UUID) -> None:
    """Lock the run of a proposed action, which every decision on its actions locks first.

    The chat's decisions, the inbox's and the expiry job all lock the run before its actions and
    approvals, so two of them racing on one run wait for each other instead of deadlocking.
    """
    run_id = await session.scalar(
        select(AgentActionRow.run_id).where(AgentActionRow.id == action_id)
    )
    if run_id is not None:
        await session.execute(
            select(AgentRunRow.id).where(AgentRunRow.id == run_id).with_for_update()
        )


async def settle_agent_action(
    session: AsyncSession,
    action_id: uuid.UUID,
    *,
    approved: bool,
    note: str | None,
    principal: Principal,
) -> dict[str, Any]:
    """Record the asker's inbox decision on a proposed action.

    The run's row is locked already (`lock_run_of`). Once none of the run's actions is still
    proposed, the run is queued, and executes what was approved.

    Args:
        session: The asker's session.
        action_id: The action.
        approved: Whether the asker approved it.
        note: The asker's note.
        principal: The asker.

    Returns:
        The decision's payload: the action and its run.

    Raises:
        NotFound: If the action is not the caller's.
        ApprovalDecided: If it is no longer proposed, its run no longer waits, or it expired.
    """
    proposal = await session.scalar(
        select(AgentActionRow).where(AgentActionRow.id == action_id).with_for_update()
    )
    if proposal is None or proposal.user_id != principal.user_id:
        raise NotFound("There is no such proposed action.")
    run = await session.get(AgentRunRow, proposal.run_id)
    if proposal.status is not ActionStatus.PROPOSED or (
        run is None or run.status is not RunStatus.WAITING_APPROVAL
    ):
        raise ApprovalDecided("This proposed action was decided already, or its run ended.")
    now = session_clock(session).now()
    due_at = await session.scalar(
        select(Approval.due_at).where(Approval.id == proposal.approval_id)
    )
    if due_at is not None and due_at <= now:
        raise ApprovalDecided("This proposed action expired.")
    proposal.status = ActionStatus.APPROVED if approved else ActionStatus.REJECTED
    proposal.decided_via = DecisionChannel.INBOX
    proposal.decided_by = principal.user_id
    proposal.decided_at = now
    proposal.decision_note = note
    await session.flush()
    # Each action is written out whole, as the audit filter's vocabulary test reads it.
    if approved:  # noqa: SIM108
        action = "agent_action.approved"
    else:
        action = "agent_action.rejected"
    await audit.record(
        session,
        action=action,
        entity_type="agent_action",
        entity_id=proposal.id,
        before={"status": ActionStatus.PROPOSED},
        after={"status": proposal.status, "decided_via": DecisionChannel.INBOX, "note": note},
    )
    await requeue_run(session, proposal.run_id, now=now)
    return {"action_id": proposal.id, "run_id": proposal.run_id}
