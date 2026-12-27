"""Opening and closing approvals, and choosing who decides.

Modules that need a decision (leave, attendance corrections, payroll runs, bank-account
changes) open an approval here; the decision itself is taken through
`verve.modules.approvals.service`, which calls back into those modules.

For leave and attendance corrections the approver is the person's manager. When there is no
manager, or the manager is on approved leave that day (or cannot approve: no active user with a
role that approves leave), it is the manager's manager (skip level); when that fails too, HR
decides as a group. Payroll runs and bank-account changes always go to HR as a group. Nobody
ever decides their own request, but for the changes proposed for a person, by the assistant or
by an MCP client acting with their access token, which that person alone confirms (rule
`requester`).
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.permissions import Permission, permissions_for
from verve.core.rls import system_role
from verve.core.security import Role
from verve.modules.approvals.models import (
    Approval,
    ApprovalKind,
    ApprovalStatus,
    ApproverRule,
    SubjectType,
)
from verve.modules.identity.models import User
from verve.modules.leave.models import Availability, AvailabilityStatus
from verve.modules.org.models import Employee, EmployeeStatus

# A decision is expected within two days; reminders start one day before that.
APPROVAL_SLA: Final = timedelta(hours=48)
# The assistant's proposals wait a day for their asker, then expire.
AGENT_ACTION_SLA: Final = timedelta(hours=24)
# An MCP client's proposals wait 15 minutes: an editor's session is short, an old change a risk.
MCP_ACTION_SLA: Final = timedelta(minutes=15)
# How long each kind of proposal waits for its person.
PROPOSAL_SLA: Final = {
    SubjectType.AGENT_ACTION: AGENT_ACTION_SLA,
    SubjectType.MCP_ACTION: MCP_ACTION_SLA,
}
APPROVER_ROLES: Final = tuple(
    role for role in Role if Permission.LEAVE_APPROVE in permissions_for(role)
)


@dataclass(frozen=True, slots=True)
class Resolution:
    """Who decides a request.

    Attributes:
        rule: How the approver was chosen.
        approver_id: The approver; `None` when HR decides as a group.
    """

    rule: ApproverRule
    approver_id: uuid.UUID | None


async def is_away(session: AsyncSession, employee_id: uuid.UUID, on: date) -> bool:
    """Return whether someone is on approved leave on `on`, from the public availability."""
    away = await session.scalar(
        select(
            exists().where(
                Availability.employee_id == employee_id,
                Availability.status == AvailabilityStatus.APPROVED,
                Availability.starts_on <= on,
                Availability.ends_on >= on,
            )
        )
    )
    return bool(away)


async def resolve_approver(session: AsyncSession, employee: Employee, on: date) -> Resolution:
    """Choose who decides a request of `employee` made on `on`.

    Args:
        session: The session.
        employee: The person the request is for.
        on: The day the request is made.

    Returns:
        The manager, else the skip-level manager, else HR.
    """
    manager = await _available(session, employee.manager_id, employee.id, on)
    if manager is not None:
        return Resolution(ApproverRule.MANAGER, manager.id)
    direct = await session.get(Employee, employee.manager_id) if employee.manager_id else None
    if direct is not None:
        skip_level = await _available(session, direct.manager_id, employee.id, on)
        if skip_level is not None:
            return Resolution(ApproverRule.SKIP_LEVEL, skip_level.id)
    return Resolution(ApproverRule.HR, None)


async def _available(
    session: AsyncSession, candidate_id: uuid.UUID | None, requester_id: uuid.UUID, on: date
) -> Employee | None:
    """Return the candidate approver if they can decide, else `None`.

    They can when they are not the requester, still work here, are not away that day, and sign
    in with a role that approves leave.
    """
    if candidate_id is None or candidate_id == requester_id:
        return None
    candidate = await session.get(Employee, candidate_id)
    if candidate is None or candidate.status is EmployeeStatus.EXITED:
        return None
    if await is_away(session, candidate.id, on):
        return None
    return candidate if await may_approve(session, candidate.id) else None


async def may_approve(session: AsyncSession, employee_id: uuid.UUID) -> bool:
    """Return whether someone has an active user whose role approves leave."""
    # Users are private to their owners and admins; the check needs only a yes or no.
    async with system_role(session):
        found = await session.scalar(
            select(
                exists().where(
                    User.employee_id == employee_id,
                    User.is_active,
                    User.role.in_(APPROVER_ROLES),
                )
            )
        )
    return bool(found)


async def open_approval(  # noqa: PLR0913 - keyword-only, one per property of the approval
    session: AsyncSession,
    *,
    subject_type: SubjectType,
    subject_id: uuid.UUID,
    employee: Employee,
    rule: ApproverRule | None = None,
    due_at: datetime | None = None,
) -> Approval:
    """Open a pending approval for a request, choosing its approver as of today.

    A change proposed for a person (`SubjectType.AGENT_ACTION` by the assistant,
    `SubjectType.MCP_ACTION` by an MCP client; rule `requester`) waits for that person's own
    confirmation, a day or 15 minutes; every other request for its approver's, two days.

    Args:
        session: The session of the request.
        subject_type: What is decided.
        subject_id: The request's id.
        employee: The person the request is for, or who asked for it.
        rule: `ApproverRule.HR` to leave the decision to HR as a group, `ApproverRule.REQUESTER`
            for a proposed change; by default the approver is chosen from the reporting line.
        due_at: When the decision is due, when the request already has a deadline (an MCP
            client's change that falls back to the inbox keeps its own); by default its kind's.

    Returns:
        The new approval.

    Raises:
        ValueError: If `rule` names the reporting line directly, or a proposed change and the
            rule `requester` do not go together.
    """
    clock = session_clock(session)
    proposed = subject_type in PROPOSAL_SLA
    if proposed != (rule is ApproverRule.REQUESTER):
        raise ValueError("Only a proposed change, and every proposed change, is the requester's.")
    if rule is None:
        resolution = await resolve_approver(session, employee, clock.today())
    elif rule is ApproverRule.HR:
        resolution = Resolution(ApproverRule.HR, None)
    elif rule is ApproverRule.REQUESTER:
        resolution = Resolution(ApproverRule.REQUESTER, employee.id)
    else:
        raise ValueError(f"An approval cannot be opened for {rule} directly.")
    approval = Approval(
        subject_type=subject_type,
        subject_id=subject_id,
        kind=ApprovalKind.AGENT_ACTION if proposed else ApprovalKind.BUSINESS,
        requested_by=employee.id,
        approver_rule=resolution.rule,
        approver_id=resolution.approver_id,
        status=ApprovalStatus.PENDING,
        decision_note=None,
        decided_by=None,
        decided_at=None,
        due_at=due_at or clock.now() + PROPOSAL_SLA.get(subject_type, APPROVAL_SLA),
        reminded_on=None,
    )
    # Approvals are written only by the services, never directly by a user's role.
    async with system_role(session):
        session.add(approval)
    return approval


async def pending_approval(
    session: AsyncSession, subject_type: SubjectType, subject_id: uuid.UUID
) -> Approval | None:
    """Return the pending approval of a request, locked until the transaction ends."""
    async with system_role(session):
        return await session.scalar(
            select(Approval)
            .where(
                Approval.subject_type == subject_type,
                Approval.subject_id == subject_id,
                Approval.status == ApprovalStatus.PENDING,
            )
            .with_for_update()
        )


async def withdraw_approval(
    session: AsyncSession, approval: Approval, by_user: uuid.UUID | None
) -> None:
    """Close a pending approval because its request was withdrawn by the person who asked.

    A real change of the approval's state, so its version moves on: an approver holding the old
    version gets a clear conflict instead of deciding something that no longer exists.
    """
    async with system_role(session):
        approval.status = ApprovalStatus.CANCELLED
        approval.decided_by = by_user
        approval.decided_at = session_clock(session).now()
