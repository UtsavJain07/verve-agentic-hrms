"""The Command Center summary: headcount, recent joiners, and people per department and office."""

from datetime import date, timedelta
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.dashboard.schemas import (
    DashboardSummary,
    DepartmentHeadcount,
    LocationHeadcount,
)
from verve.modules.org.cards import CURRENT_STATUSES, card_from_row, card_query, sort_name
from verve.modules.org.models import Department, Employee, EmployeeStatus, Location
from verve.modules.org.schemas import DepartmentRef, LocationRef

JOINER_WINDOW: Final = timedelta(days=30)
# Enough for any month of hiring at this company's size; the response stays small.
MAX_JOINERS: Final = 50


async def summary(session: AsyncSession, today: date) -> DashboardSummary:
    """Return the Command Center's numbers as of `today` (the application clock's date).

    Args:
        session: The signed-in user's session.
        today: The day the numbers describe.

    Returns:
        The summary.
    """
    current = Employee.status.in_(CURRENT_STATUSES)
    headcount = await session.scalar(select(func.count()).select_from(Employee).where(current))
    active = await session.scalar(
        select(func.count()).select_from(Employee).where(Employee.status == EmployeeStatus.ACTIVE)
    )
    joiners = (
        await session.execute(
            card_query()
            .where(current, Employee.join_date.between(today - JOINER_WINDOW, today))
            .order_by(Employee.join_date.desc(), sort_name(), Employee.id)
            .limit(MAX_JOINERS)
        )
    ).all()
    return DashboardSummary(
        headcount=headcount or 0,
        active=active or 0,
        joiners_last_30_days=[card_from_row(row) for row in joiners],
        by_department=await _by_department(session),
        by_location=await _by_location(session),
        as_of=today,
    )


async def _by_department(session: AsyncSession) -> list[DepartmentHeadcount]:
    people = func.count(Employee.id)
    rows = await session.execute(
        select(Department.id, Department.name, Department.hue, people.label("headcount"))
        .outerjoin(
            Employee,
            (Employee.department_id == Department.id) & Employee.status.in_(CURRENT_STATUSES),
        )
        .group_by(Department.id, Department.name, Department.hue)
        .order_by(people.desc(), Department.name)
    )
    return [
        DepartmentHeadcount(
            department=DepartmentRef(id=row.id, name=row.name, hue=row.hue),
            headcount=row.headcount,
        )
        for row in rows
    ]


async def _by_location(session: AsyncSession) -> list[LocationHeadcount]:
    people = func.count(Employee.id)
    rows = await session.execute(
        select(Location.id, Location.name, Location.city, people.label("headcount"))
        .outerjoin(
            Employee,
            (Employee.location_id == Location.id) & Employee.status.in_(CURRENT_STATUSES),
        )
        .group_by(Location.id, Location.name, Location.city)
        .order_by(people.desc(), Location.name)
    )
    return [
        LocationHeadcount(
            location=LocationRef(id=row.id, name=row.name, city=row.city),
            headcount=row.headcount,
        )
        for row in rows
    ]
