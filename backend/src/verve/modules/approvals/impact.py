"""The impact brief of a leave approval: who else is out, team coverage, balance and policy.

The brief reads only the public availability for the team, and the requester's own balance,
which the approver may see. The same data always gives the same brief: every list is sorted and
the arithmetic is whole numbers.
"""

import uuid
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.workdays import working_days
from verve.modules.approvals.schemas import DayCoverage, ImpactBrief, ImpactFlag
from verve.modules.leave.ledger import Policy
from verve.modules.leave.models import Availability
from verve.modules.leave.models import LeaveRequest as LeaveRequestRow
from verve.modules.leave.models import LeaveType as LeaveTypeRow
from verve.modules.leave.service import absences, balance_of, pending_days
from verve.modules.org.models import Employee, EmployeeStatus
from verve.modules.time.service import days_off

FULL_COVERAGE: Final = 100


def coverage_by_day(
    team_size: int, days: Sequence[date], out: Iterable[tuple[uuid.UUID, date, date]]
) -> list[DayCoverage]:
    """Return the team's coverage on each day.

    Args:
        team_size: How many people the team has, the requester included.
        days: The working days of the leave.
        out: Who is out from when to when (both included), the requester's own leave included.

    Returns:
        One entry per day: how many are out and in, and the share in as a whole percentage
        (rounded down, so a team is never shown better covered than it is).
    """
    ranges = list(out)
    result = []
    for day in days:
        absent = len({person for person, start, end in ranges if start <= day <= end})
        present = max(team_size - absent, 0)
        coverage = present * FULL_COVERAGE // team_size if team_size else FULL_COVERAGE
        result.append(DayCoverage(date=day, out=absent, present=present, coverage=coverage))
    return result


def impact_flags(policy: Policy, days: Decimal, balance_after: Decimal) -> list[ImpactFlag]:
    """Return the policy points of a request of `days`, in a fixed order."""
    checks = [
        (
            policy.max_consecutive is not None and days > policy.max_consecutive,
            ImpactFlag.OVER_MAX_CONSECUTIVE,
        ),
        (
            policy.doc_after_days is not None and days > policy.doc_after_days,
            ImpactFlag.DOCUMENT_NEEDED,
        ),
        (balance_after < 0, ImpactFlag.NEGATIVE_BALANCE),
    ]
    return [flag for raised, flag in checks if raised]


async def impact_brief(session: AsyncSession, request: LeaveRequestRow) -> ImpactBrief:
    """Return the impact brief of approving a leave request.

    Args:
        session: The approver's session (they may see the requester's balance).
        request: The request.

    Returns:
        The brief.
    """
    requester = await session.get(Employee, request.employee_id)
    leave_type = await session.get(LeaveTypeRow, request.leave_type_id)
    if requester is None or leave_type is None:  # pragma: no cover - foreign keys guarantee them
        raise LookupError("The request refers to a missing person or leave type.")
    team = await _team_of(session, requester)
    holidays = await days_off(session, requester.location_id, request.start_date, request.end_date)
    working = working_days(
        request.start_date, request.start_half, request.end_date, request.end_half, holidays
    )
    others = [person for person in team if person != requester.id]
    team_out = await absences(session, others, request.start_date, request.end_date)
    out = [
        (row.employee_id, row.starts_on, row.ends_on)
        for row in await _availability_of(session, others, request.start_date, request.end_date)
    ]
    out.append((requester.id, request.start_date, request.end_date))
    days = coverage_by_day(len(team), working.working_dates, out)
    balance = await balance_of(session, requester.id, leave_type.id)
    waiting = await pending_days(session, requester.id, leave_type.id, excluding=request.id)
    after = balance - waiting - request.days
    return ImpactBrief(
        team_size=len(team),
        team_out=team_out,
        days=days,
        coverage=min((day.coverage for day in days), default=FULL_COVERAGE),
        balance_before=balance,
        pending_days=waiting,
        balance_after=after,
        flags=impact_flags(Policy.of(leave_type), request.days, after),
    )


async def _team_of(session: AsyncSession, requester: Employee) -> list[uuid.UUID]:
    """Return the requester and the other people who report to the same manager."""
    if requester.manager_id is None:
        return [requester.id]
    peers = await session.scalars(
        select(Employee.id)
        .where(
            Employee.manager_id == requester.manager_id,
            Employee.status != EmployeeStatus.EXITED,
        )
        .order_by(Employee.id)
    )
    team = list(peers)
    return team if requester.id in team else [*team, requester.id]


async def _availability_of(
    session: AsyncSession, people: Sequence[uuid.UUID], start: date, end: date
) -> Sequence[Availability]:
    if not people:
        return []
    rows = await session.scalars(
        select(Availability).where(
            Availability.employee_id.in_(people),
            Availability.starts_on <= end,
            Availability.ends_on >= start,
        )
    )
    return rows.all()
