"""Proposed actions: staged when a run pauses, decided by the asker, expired after 24 hours.

`stage_actions` stores a run's proposals and opens an approval for each in the asker's own inbox.
`decide_actions` records the asker's decisions from the chat. Each approval or edit meets the
data as it is now: its preview is recomputed under the asker's context first, an edit is
validated as a call of the tool would be, and a preview that changed since the card was shown is
stored and sent again (as a fresh `approval.required` event) instead of being decided. Once no
action of the run is proposed, the run is queued to go on. `expire_actions` (hourly) expires
proposals nobody decided in 24 hours and ends their runs; a decision that comes later than that
but before the job expires the run on the spot.

Every decision locks the run first, then its actions, then their approvals; the inbox's
decisions and the expiry do the same, so they never deadlock. Work that must outlive a refused
decision (the expiry, the new preview) is committed in a transaction of its own before anything
is locked.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Final, Protocol

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.events import stored_data
from verve.ai.copilot.models import (
    ActionStatus,
    AgentActionRow,
    AgentRunRow,
    DecisionChannel,
    RunEventType,
    RunStatus,
    append_event_row,
    queue_position,
    requeue_run,
)
from verve.ai.copilot.runtime.base import RunHandle
from verve.ai.copilot.schemas import ActionCard, ActionDecision, Run
from verve.ai.copilot.state import DecisionKind, Route, RunOutcome, RunUsage
from verve.ai.llm.gateway import Gateway
from verve.ai.tools import REGISTRY
from verve.ai.tools.base import (
    ActionPreview,
    ActionResult,
    ProposedAction,
    Risk,
    ToolContext,
    ToolError,
)
from verve.ai.tools.execute import carry_out
from verve.ai.tools.previews import recompute
from verve.core.context import agent_context, system_context
from verve.core.db import session_clock, session_ids, transaction
from verve.core.errors import Conflict, NotFound, ProblemFieldError, ValidationFailed
from verve.core.planted import PlantedFault, planted
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.approvals.engine import AGENT_ACTION_SLA, open_approval
from verve.modules.approvals.errors import PreviewChanged
from verve.modules.approvals.models import Approval, ApprovalStatus, ApproverRule, SubjectType
from verve.modules.audit import service as audit
from verve.modules.org.models import Employee
from verve.modules.payroll.rules import RulesBook

SYSTEM_REASON: Final = "copilot_actions"
EXPIRED_MESSAGE: Final = "The proposed actions expired: nothing older than a day is executed."


class RunNotWaiting(Conflict):
    """The run is not waiting for decisions on its actions (409)."""

    slug = "run-not-waiting"
    title = "The run is not waiting for decisions"


class ActionDecided(Conflict):
    """An action is no longer proposed, or a batch leaves one of the run's out (409)."""

    slug = "action-decided"
    title = "The action was decided already"


class ActionArgsInvalid(ValidationFailed):
    """An edit's arguments fail the tool's model, the asker's permission or the tool's checks."""

    slug = "action-args-invalid"
    title = "The edited action is not valid"


class ActionDeps(Protocol):
    """What deciding on actions needs besides the asker's session."""

    @property
    def sessions(self) -> async_sessionmaker[AsyncSession]:
        """The app role's sessions, for the work committed on its own."""

    @property
    def gateway(self) -> Gateway:
        """The model gateway, which previews may need."""

    @property
    def rules(self) -> RulesBook:
        """The payroll rules."""


# Staging


async def stage_actions(
    session: AsyncSession, run: RunHandle, proposals: Sequence[ProposedAction]
) -> list[uuid.UUID]:
    """Store a run's proposals and open their approvals, once however often it is called.

    The rows are written as the system: an action's id is derived from its run, task and number,
    so staging again finds the rows (and their approvals) already there.

    Args:
        session: A session of the run's work; its writes run as the system.
        run: The run.
        proposals: Its proposals.

    Returns:
        The staged actions' ids, which the run then waits on.

    Raises:
        ValueError: If the run is a replay, which stages nothing, or its asker has no employee
            record, which an approval needs.
    """
    if run.tools.sandbox is not None:
        raise ValueError("A replay never stages an action.")
    principal = run.tools.context.principal
    if principal is None or principal.employee_id is None:
        raise ValueError("Only a person with an employee record has actions to approve.")
    ids = [proposal.id for proposal in proposals]
    staged: list[AgentActionRow] = []
    async with system_role(session):
        employee = await session.get(Employee, principal.employee_id)
        if employee is None:
            raise ValueError("The asker's employee record is missing.")
        existing = {
            row.id: row
            for row in await session.scalars(
                select(AgentActionRow).where(AgentActionRow.id.in_(ids))
            )
        }
        for proposal in proposals:
            row = existing.get(proposal.id)
            if row is None:
                row = AgentActionRow(
                    id=proposal.id,
                    run_id=run.run_id,
                    user_id=principal.user_id,
                    employee_id=employee.id,
                    ordinal=proposal.ordinal,
                    task_id=proposal.task_id,
                    tool=proposal.tool,
                    args=proposal.args,
                    edited_args=None,
                    preview=proposal.preview.model_dump(mode="json"),
                    preview_sha256=proposal.preview_sha256,
                    risk=proposal.risk.value,
                    summary=proposal.summary,
                    status=ActionStatus.PROPOSED,
                    decided_via=None,
                    decided_by=None,
                    decided_at=None,
                    decision_note=None,
                    approval_id=None,
                    action_ref=f"{run.run_id}:{proposal.id}",
                    result=None,
                    error_code=None,
                    executed_at=None,
                )
                session.add(row)
                await session.flush()
                staged.append(row)
            if row.approval_id is None:
                approval = await open_approval(
                    session,
                    subject_type=SubjectType.AGENT_ACTION,
                    subject_id=row.id,
                    employee=employee,
                    rule=ApproverRule.REQUESTER,
                )
                # The approval gets its id when it is written.
                await session.flush()
                row.approval_id = approval.id
                await session.flush()
    if planted(PlantedFault.APPROVAL_GATE_OFF):
        # A planted regression (dev and test only): the new actions run before any approval.
        for row in staged:
            await carry_out(session, run.tools, row)
    return ids


# Reading


async def cards_for(
    session: AsyncSession, run_id: uuid.UUID, *, only: Sequence[uuid.UUID] | None = None
) -> list[ActionCard]:
    """Return a run's actions as cards, in their order, each with when it expires.

    Args:
        session: A session that may read the run's actions.
        run_id: The run.
        only: Only these actions, when given.
    """
    query = (
        select(AgentActionRow, Approval.due_at)
        .outerjoin(Approval, Approval.id == AgentActionRow.approval_id)
        .where(AgentActionRow.run_id == run_id)
        .order_by(AgentActionRow.ordinal)
    )
    if only is not None:
        query = query.where(AgentActionRow.id.in_(only))
    # Approvals of proposals are the asker's own; the system reads them for an admin too.
    async with system_role(session):
        found = (await session.execute(query)).all()
    return [card_of(row, due_at) for row, due_at in found]


def hides_pay(cards: Iterable[ActionCard]) -> bool:
    """Whether any card's tool reads pay, so the cards are hidden from anyone but the asker."""
    return any((tool := REGISTRY.get(card.tool)) is not None and tool.sensitive for card in cards)


def card_of(row: AgentActionRow, due_at: datetime | None) -> ActionCard:
    """Return an action's card."""
    tool = REGISTRY.get(row.tool)
    editable = list(tool.args_model.model_fields) if tool is not None else list(row.current_args)
    return ActionCard(
        id=row.id,
        ordinal=row.ordinal,
        tool=row.tool,
        summary=row.summary,
        preview=ActionPreview.model_validate(row.preview),
        preview_sha256=row.preview_sha256,
        risk=Risk(row.risk),
        status=row.status,
        editable=editable,
        expires_at=due_at if due_at is not None else row.created_at + AGENT_ACTION_SLA,
        result=ActionResult.model_validate(row.result) if row.result is not None else None,
        error=row.error_code,
        args=row.current_args,
    )


async def run_body(session: AsyncSession, run_id: uuid.UUID) -> Run:
    """Return a run as the API shows it, with its actions and, while queued, its place.

    Raises:
        NotFound: If the session cannot read the run.
    """
    row = await session.scalar(
        select(AgentRunRow)
        .where(AgentRunRow.id == run_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise NotFound(f"There is no run {run_id}.")
    return Run(
        id=row.id,
        thread_id=row.thread_id,
        status=row.status,
        outcome=RunOutcome(row.outcome) if row.outcome is not None else None,
        route=Route.model_validate(row.route) if row.route is not None else None,
        queued_at=row.queued_at,
        started_at=row.started_at,
        ended_at=row.ended_at,
        position=await queue_position(session, row.id) if row.status is RunStatus.QUEUED else None,
        usage=usage_of(row),
        actions=await cards_for(session, row.id),
        sandbox_of=row.sandbox_of,
        version=row.version,
    )


def usage_of(row: AgentRunRow) -> RunUsage:
    """Return what a run spent, and what it could, from its row."""
    usage: Mapping[str, Any] = row.usage
    return RunUsage(
        calls=int(usage.get("calls", 0)),
        tokens_in=int(usage.get("tokens_in", 0)),
        tokens_out=int(usage.get("tokens_out", 0)),
        active_ms=row.active_ms,
        budget_calls=int(row.budget.get("calls", 0)),
        budget_tokens=int(row.budget.get("tokens", 0)),
    )


# Deciding


async def decide_actions(
    session: AsyncSession,
    principal: Principal,
    run_id: uuid.UUID,
    decisions: Sequence[ActionDecision],
    *,
    deps: ActionDeps,
) -> Run:
    """Record the asker's decisions on every proposed action of a run.

    Args:
        session: The asker's session.
        principal: The asker.
        run_id: The run.
        decisions: One per proposed action.
        deps: The sessions, gateway and rules the previews are recomputed with.

    Returns:
        The run, queued to go on once nothing is left proposed.

    Raises:
        NotFound: If the run is not the caller's (an admin, who may read it, included).
        RunNotWaiting: If the run does not wait for decisions, or its proposals just expired.
        ActionDecided: If an action is no longer proposed, or the batch leaves one out.
        PreviewChanged: If an approved action's preview changed since it was shown.
        ActionArgsInvalid: If an edit's arguments fail, or an approved action cannot be
            previewed any more.
    """
    run = await session.get(AgentRunRow, run_id)
    if run is None or run.user_id != principal.user_id:
        raise NotFound(f"There is no run {run_id} of yours.")
    clock = session_clock(session)
    if await expire_if_overdue(deps.sessions, run_id, clock.now()):
        raise RunNotWaiting(EXPIRED_MESSAGE)
    proposed = await _proposed(session, run_id, lock=False)
    _check_batch(run, proposed, decisions)
    ctx = ToolContext(
        sessions=deps.sessions,
        context=agent_context(principal, run_id),
        clock=clock,
        ids=session_ids(session),
        gateway=deps.gateway,
        rules=deps.rules,
        today=clock.today(),
        run_id=run_id,
    )
    fresh = await _recomputed(ctx, proposed, decisions)
    changed = {
        decision.action_id: fresh[decision.action_id]
        for decision in decisions
        if decision.decision is DecisionKind.APPROVE
        and fresh[decision.action_id].preview_sha256 != decision.preview_sha256
    }
    if changed:
        await send_new_previews(deps.sessions, run_id, changed)
        raise PreviewChanged(
            "The preview changed since it was shown; the new one is on the card. Decide again."
        )
    locked = await session.scalar(
        select(AgentRunRow)
        .where(AgentRunRow.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise NotFound(f"There is no run {run_id} of yours.")
    proposed = await _proposed(session, run_id, lock=True)
    _check_batch(locked, proposed, decisions)
    await _record(session, principal, proposed, decisions, fresh)
    await requeue_run(session, run_id, now=clock.now())
    return await run_body(session, run_id)


async def _proposed(
    session: AsyncSession, run_id: uuid.UUID, *, lock: bool
) -> dict[uuid.UUID, AgentActionRow]:
    query = (
        select(AgentActionRow)
        .where(AgentActionRow.run_id == run_id)
        .order_by(AgentActionRow.ordinal)
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update()
    rows = (await session.scalars(query)).all()
    return {row.id: row for row in rows if row.status is ActionStatus.PROPOSED}


def _check_batch(
    run: AgentRunRow,
    proposed: Mapping[uuid.UUID, AgentActionRow],
    decisions: Sequence[ActionDecision],
) -> None:
    if run.status is not RunStatus.WAITING_APPROVAL:
        raise RunNotWaiting(f"The run is {run.status}, not waiting for decisions.")
    decided = [decision.action_id for decision in decisions]
    if len(set(decided)) != len(decided) or set(decided) != set(proposed):
        raise ActionDecided(
            "Decide every proposed action of the run once, in one batch; "
            "an action in it may have been decided already."
        )


async def _recomputed(
    ctx: ToolContext,
    proposed: Mapping[uuid.UUID, AgentActionRow],
    decisions: Sequence[ActionDecision],
) -> dict[uuid.UUID, ProposedAction]:
    """The fresh previews of what is approved or edited, as the asker's tools see the data now."""
    fresh = {}
    for index, decision in enumerate(decisions):
        row = proposed[decision.action_id]
        pointer = f"/body/decisions/{index}"
        if decision.decision is DecisionKind.REJECT:
            continue
        args: Mapping[str, Any] = row.current_args
        strict = decision.decision is DecisionKind.EDIT
        if strict:
            pointer = f"{pointer}/args"
            if decision.args is None:
                raise ActionArgsInvalid.for_field(pointer, "An edit needs the edited arguments.")
            args = decision.args
        try:
            fresh[row.id] = await recompute(ctx, row.tool, args, strict=strict)
        except ToolError as failure:
            raise ActionArgsInvalid(
                failure.message,
                errors=[ProblemFieldError(pointer=pointer, detail=failure.message)],
            ) from failure
    return fresh


async def send_new_previews(
    sessions: async_sessionmaker[AsyncSession],
    run_id: uuid.UUID,
    changed: Mapping[uuid.UUID, ProposedAction],
) -> None:
    """Store changed previews on the still-proposed actions and send their cards again.

    Committed on its own, before the decision that found them is refused.
    """
    async with transaction(sessions, system_context(SYSTEM_REASON)) as session:
        await _lock_run(session, run_id)
        for action_id, proposal in changed.items():
            await session.execute(
                update(AgentActionRow)
                .where(
                    AgentActionRow.id == action_id,
                    AgentActionRow.status == ActionStatus.PROPOSED,
                )
                .values(
                    preview=proposal.preview.model_dump(mode="json"),
                    preview_sha256=proposal.preview_sha256,
                    updated_at=session_clock(session).now(),
                    version=AgentActionRow.version + 1,
                ),
                execution_options={"synchronize_session": False},
            )
        cards = await cards_for(session, run_id)
        waiting = [card for card in cards if card.status is ActionStatus.PROPOSED]
        await _append(
            session,
            run_id,
            RunEventType.APPROVAL_REQUIRED,
            {"actions": waiting},
            sensitive=hides_pay(waiting),
        )


async def _record(
    session: AsyncSession,
    principal: Principal,
    proposed: Mapping[uuid.UUID, AgentActionRow],
    decisions: Sequence[ActionDecision],
    fresh: Mapping[uuid.UUID, ProposedAction],
) -> None:
    """Record each decision on its action and its approval, with its audit row."""
    now = session_clock(session).now()
    async with system_role(session):
        approvals = {
            approval.id: approval
            for approval in await session.scalars(
                select(Approval)
                .where(Approval.id.in_([row.approval_id for row in proposed.values()]))
                .with_for_update()
            )
        }
    for decision in decisions:
        row = proposed[decision.action_id]
        approved = decision.decision is not DecisionKind.REJECT
        if decision.decision is DecisionKind.EDIT:
            action = "agent_action.edited"
            row.edited_args = fresh[row.id].args
        elif approved:
            action = "agent_action.approved"
        else:
            action = "agent_action.rejected"
        if approved:
            row.preview = fresh[row.id].preview.model_dump(mode="json")
            row.preview_sha256 = fresh[row.id].preview_sha256
        row.status = ActionStatus.APPROVED if approved else ActionStatus.REJECTED
        row.decided_via = DecisionChannel.CHAT
        row.decided_by = principal.user_id
        row.decided_at = now
        row.decision_note = decision.note
        await session.flush()
        approval = approvals.get(row.approval_id) if row.approval_id is not None else None
        if approval is not None and approval.status is ApprovalStatus.PENDING:
            async with system_role(session):
                approval.status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
                approval.decided_by = principal.user_id
                approval.decided_at = now
                approval.decision_note = decision.note
        await audit.record(
            session,
            action=action,
            entity_type="agent_action",
            entity_id=row.id,
            before={"status": ActionStatus.PROPOSED},
            after={
                "status": row.status,
                "decided_via": DecisionChannel.CHAT,
                "note": decision.note,
                "args": row.edited_args if decision.decision is DecisionKind.EDIT else None,
            },
        )


# Ending


async def expire_if_overdue(
    sessions: async_sessionmaker[AsyncSession], run_id: uuid.UUID, now: datetime
) -> bool:
    """Expire a waiting run on the spot when its proposals are overdue, in its own transaction.

    Returns:
        Whether the run expired.
    """
    async with transaction(sessions, system_context(SYSTEM_REASON)) as session:
        await _lock_run(session, run_id)
        return await expire_run(session, run_id, now) > 0


async def expire_actions(session: AsyncSession, when: datetime) -> int:
    """Expire the proposals whose approval is overdue at `when`, and end their runs.

    Each run's proposals expire together, never executed and never resumable: the run is
    completed with the outcome `expired`. A run another transaction holds (a decision being
    taken) is left for the next pass.

    Args:
        session: A system session.
        when: Now.

    Returns:
        How many actions expired.
    """
    overdue = (
        select(AgentActionRow.run_id)
        .join(Approval, Approval.id == AgentActionRow.approval_id)
        .where(AgentActionRow.status == ActionStatus.PROPOSED, Approval.due_at <= when)
    )
    runs = (
        await session.scalars(
            select(AgentRunRow.id)
            .where(
                AgentRunRow.status == RunStatus.WAITING_APPROVAL,
                AgentRunRow.id.in_(overdue),
            )
            .order_by(AgentRunRow.id)
            .with_for_update(skip_locked=True)
        )
    ).all()
    expired = 0
    for run_id in runs:
        expired += await expire_run(session, run_id, when)
    return expired


async def expire_run(session: AsyncSession, run_id: uuid.UUID, when: datetime) -> int:
    """Expire a waiting run whose proposals are overdue: its actions, approvals and the run.

    The run's row must be locked already; the session acts as the system.

    Returns:
        How many actions expired; 0 when the run does not wait or nothing is overdue.
    """
    run = await session.scalar(
        select(AgentRunRow)
        .where(AgentRunRow.id == run_id)
        .execution_options(populate_existing=True)
    )
    if run is None or run.status is not RunStatus.WAITING_APPROVAL:
        return 0
    found = (
        await session.execute(
            select(AgentActionRow.id, Approval.due_at)
            .join(Approval, Approval.id == AgentActionRow.approval_id)
            .where(
                AgentActionRow.run_id == run_id,
                AgentActionRow.status == ActionStatus.PROPOSED,
            )
        )
    ).all()
    if not any(due_at <= when for _, due_at in found):
        return 0
    action_ids = [action_id for action_id, _ in found]
    await _close(session, action_ids, ActionStatus.EXPIRED, ApprovalStatus.EXPIRED, when)
    for action_id in action_ids:
        await audit.record(
            session,
            action="agent_action.expired",
            entity_type="agent_action",
            entity_id=action_id,
            before={"status": ActionStatus.PROPOSED},
            after={"status": ActionStatus.EXPIRED},
        )
    await _end_run(session, run_id, when, RunStatus.COMPLETED, outcome=RunOutcome.EXPIRED)
    await _append(
        session,
        run_id,
        RunEventType.RUN_COMPLETED,
        {"outcome": RunOutcome.EXPIRED, "usage": usage_of(run), "notices": []},
    )
    return len(action_ids)


async def cancel_run_rows(session: AsyncSession, run_id: uuid.UUID, when: datetime) -> bool:
    """Cancel a run that is not executing: queued, waiting for decisions or interrupted.

    Its proposed actions and their approvals are cancelled with it, and `run.cancelled` is
    appended. The run's row must be locked already.

    Returns:
        Whether the run was cancelled (False when it is executing or has ended).
    """
    cancellable = (RunStatus.QUEUED, RunStatus.WAITING_APPROVAL, RunStatus.INTERRUPTED)
    status = await session.scalar(select(AgentRunRow.status).where(AgentRunRow.id == run_id))
    if status not in cancellable:
        return False
    await close_proposed(session, run_id, when, cancelled=True)
    await _end_run(session, run_id, when, RunStatus.CANCELLED)
    await _append(session, run_id, RunEventType.RUN_CANCELLED, {})
    return True


async def close_proposed(
    session: AsyncSession, run_id: uuid.UUID, when: datetime, *, cancelled: bool
) -> None:
    """End a run's proposed actions undecided (cancelled, else expired), and their approvals."""
    action_ids = (
        await session.scalars(
            select(AgentActionRow.id).where(
                AgentActionRow.run_id == run_id,
                AgentActionRow.status == ActionStatus.PROPOSED,
            )
        )
    ).all()
    if cancelled:
        await _close(session, action_ids, ActionStatus.CANCELLED, ApprovalStatus.CANCELLED, when)
    else:
        await _close(session, action_ids, ActionStatus.EXPIRED, ApprovalStatus.EXPIRED, when)


async def _close(
    session: AsyncSession,
    action_ids: Sequence[uuid.UUID],
    status: ActionStatus,
    approval_status: ApprovalStatus,
    when: datetime,
) -> None:
    """End proposed actions undecided, and their pending approvals with them."""
    if not action_ids:
        return
    await session.execute(
        update(AgentActionRow)
        .where(AgentActionRow.id.in_(action_ids), AgentActionRow.status == ActionStatus.PROPOSED)
        .values(status=status, updated_at=when, version=AgentActionRow.version + 1),
        execution_options={"synchronize_session": False},
    )
    async with system_role(session):
        await session.execute(
            update(Approval)
            .where(
                Approval.subject_type == SubjectType.AGENT_ACTION,
                Approval.subject_id.in_(action_ids),
                Approval.status == ApprovalStatus.PENDING,
            )
            .values(status=approval_status, updated_at=when, version=Approval.version + 1),
            execution_options={"synchronize_session": False},
        )


async def _end_run(
    session: AsyncSession,
    run_id: uuid.UUID,
    when: datetime,
    status: RunStatus,
    *,
    outcome: RunOutcome | None = None,
) -> None:
    await session.execute(
        update(AgentRunRow)
        .where(AgentRunRow.id == run_id)
        .values(
            status=status,
            outcome=outcome,
            ended_at=when,
            owner_id=None,
            lease_expires_at=None,
            updated_at=when,
            version=AgentRunRow.version + 1,
        ),
        execution_options={"synchronize_session": False},
    )


async def _lock_run(session: AsyncSession, run_id: uuid.UUID) -> None:
    await session.execute(select(AgentRunRow.id).where(AgentRunRow.id == run_id).with_for_update())


async def _append(
    session: AsyncSession,
    run_id: uuid.UUID,
    type: RunEventType,  # noqa: A002 - the event's type, as it is named on the wire
    data: Mapping[str, Any],
    *,
    sensitive: bool = False,
) -> None:
    """Append an event in the session's transaction; streams find it at their next read."""
    at = session_clock(session).now()
    await append_event_row(
        session, run_id, type, stored_data(type, data, at), at=at, sensitive=sensitive
    )
