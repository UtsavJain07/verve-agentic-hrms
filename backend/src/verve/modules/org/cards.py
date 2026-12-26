"""Loading people's public cards: one query joins the department, office and manager.

Every endpoint that shows people (the directory, profiles, the org chart, the dashboard, the
signed-in user, the admin user list) builds `EmployeeCard`s here, so a card looks the same
everywhere.
"""

import uuid
from collections.abc import Iterable
from datetime import date
from typing import Any, Final

from sqlalchemy import ColumnElement, Row, Select, Text, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from verve.modules.org.models import Department, Employee, EmployeeStatus, Location
from verve.modules.org.schemas import DepartmentRef, EmployeeCard, LocationRef, ManagerRef

Manager = aliased(Employee, name="manager")

# People who still work here: active, or serving notice.
CURRENT_STATUSES: Final = (EmployeeStatus.ACTIVE, EmployeeStatus.NOTICE)
# SQL literals rather than bound values, so the expressions below are exactly the indexed ones.
_SPACE: Final = literal_column("' '", Text)
_EMPTY: Final = literal_column("''", Text)


def employed_on(day: date) -> ColumnElement[bool]:
    """Whether a person counts in the headcount on `day`.

    Every count (the Command Center, departments, offices, the assistant's tools) uses this, and
    Analytics' `headcount_monthly` counts the same way: joined on or before `day`, and no last day
    on or before it. A hire with a later start date counts from that date; a leaver no longer
    counts from their last day, whether or not the nightly job has marked them exited yet.
    """
    return (Employee.join_date <= day) & (Employee.exit_date.is_(None) | (Employee.exit_date > day))


def full_name(first_name: str, last_name: str) -> str:
    """Return a person's full name as cards show it."""
    return f"{first_name} {last_name}"


def sort_name() -> ColumnElement[str]:
    """Return `lower(first_name || ' ' || last_name)`, the directory's name order (indexed)."""
    return func.lower(Employee.first_name.concat(_SPACE).concat(Employee.last_name), type_=Text)


def search_name() -> ColumnElement[str]:
    """Return the lower-cased full and preferred name that name search matches (trigram index)."""
    full = Employee.first_name.concat(_SPACE).concat(Employee.last_name).concat(_SPACE)
    return func.lower(full.concat(func.coalesce(Employee.preferred_name, _EMPTY)), type_=Text)


def card_query() -> Select[*tuple[Any, ...]]:
    """Return a query of the columns `card_from_row` needs, for any filter and order."""
    return (
        select(
            Employee,
            Department.name.label("department_name"),
            Department.hue.label("department_hue"),
            Location.name.label("location_name"),
            Location.city.label("location_city"),
            Manager.first_name.label("manager_first_name"),
            Manager.last_name.label("manager_last_name"),
            Manager.code.label("manager_code"),
        )
        .join(Department, Department.id == Employee.department_id)
        .join(Location, Location.id == Employee.location_id)
        .outerjoin(Manager, Manager.id == Employee.manager_id)
    )


def card_from_row(row: Row[*tuple[Any, ...]]) -> EmployeeCard:
    """Build a card from one row of `card_query()`."""
    employee: Employee = row.Employee
    manager = None
    if employee.manager_id is not None:
        manager = ManagerRef(
            id=employee.manager_id,
            name=full_name(row.manager_first_name, row.manager_last_name),
            code=row.manager_code,
        )
    return EmployeeCard(
        id=employee.id,
        code=employee.code,
        name=full_name(employee.first_name, employee.last_name),
        preferred_name=employee.preferred_name,
        title=employee.title,
        grade=employee.grade,
        department=DepartmentRef(
            id=employee.department_id, name=row.department_name, hue=row.department_hue
        ),
        location=LocationRef(
            id=employee.location_id, name=row.location_name, city=row.location_city
        ),
        manager=manager,
        status=employee.status,
        join_date=employee.join_date,
        tile_color=employee.tile_color,
        skills=list(employee.skills),
        work_email=employee.work_email,
    )


async def load_cards(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, EmployeeCard]:
    """Return the cards of the given people, by id; unknown ids are left out."""
    wanted = set(ids)
    if not wanted:
        return {}
    rows = (await session.execute(card_query().where(Employee.id.in_(wanted)))).all()
    return {row.Employee.id: card_from_row(row) for row in rows}


async def load_card(session: AsyncSession, employee_id: uuid.UUID) -> EmployeeCard | None:
    """Return one person's card, or `None` if there is no such person."""
    return (await load_cards(session, [employee_id])).get(employee_id)
