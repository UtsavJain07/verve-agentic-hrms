"""Leave types, balances, the ledger, adjustments and the public availability.

A balance is never stored: it is the sum of the person's ledger entries for a leave type. Every
change of a balance first locks the person's row in `leave_locks`, so a check such as "is there
enough left?" always sees every entry that is already committed and no other change can slip in
between the check and the write.

Requests, their decisions and their withdrawal live in `verve.modules.leave.requests`.
"""

import uuid
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from http import HTTPStatus
from typing import Any, Final

from sqlalchemy import ColumnElement, and_, func, insert, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, session_ids
from verve.core.errors import DomainError, Forbidden, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.leave.ledger import NewEntry, Policy, adjustment_entry, can_adjust
from verve.modules.leave.models import (
    Availability,
    EntryType,
    LeaveLock,
    LedgerEntry,
    RequestStatus,
)
from verve.modules.leave.models import LeaveRequest as LeaveRequestRow
from verve.modules.leave.models import LeaveType as LeaveTypeRow
from verve.modules.leave.schemas import (
    Absence,
    Adjustment,
    Balance,
    Balances,
    LeaveType,
    LeaveTypeCreate,
    LeaveTypeUpdate,
    LedgerItem,
    TeamCalendar,
)
from verve.modules.org.cards import load_cards
from verve.modules.org.models import Employee, EmployeeStatus
from verve.modules.org.private import can_see_private
from verve.modules.time.service import office_today, own_employee

LEDGER_REF: Final = "leave_request"
MAX_CALENDAR_DAYS: Final = 92
MAX_WHO_IS_OUT_DAYS: Final = 31
MAX_ABSENCES: Final = 500
TYPE_FIELDS: Final = (
    "code",
    "name",
    "annual_quota",
    "accrual",
    "carry_forward_cap",
    "encashable",
    "half_day_allowed",
    "max_consecutive",
    "doc_after_days",
    "paid",
    "allow_negative",
    "active",
)


class InsufficientBalance(DomainError):
    """The balance cannot cover the leave or the adjustment (422)."""

    status = HTTPStatus.UNPROCESSABLE_CONTENT
    slug = "insufficient-balance"
    title = "Insufficient balance"


# Locking and balances


async def lock_balance(session: AsyncSession, employee_id: uuid.UUID) -> None:
    """Lock a person's leave balance until the transaction ends.

    Every change of a balance takes this lock first, so changes of one person's leave happen one
    after another and each sees the last one's result. People hired before leave existed get
    their lock row on first use.
    """
    # Taking a row lock needs the update policy, which only the system has; the caller has
    # already checked that the user may make the change.
    async with system_role(session):
        await session.execute(
            pg_insert(LeaveLock).values(employee_id=employee_id).on_conflict_do_nothing()
        )
        await session.execute(
            select(LeaveLock.employee_id)
            .where(LeaveLock.employee_id == employee_id)
            .with_for_update()
        )


async def balance_of(
    session: AsyncSession, employee_id: uuid.UUID, leave_type_id: uuid.UUID
) -> Decimal:
    """Return a person's balance of one leave type: the sum of their ledger entries."""
    total = await session.scalar(
        select(func.coalesce(func.sum(LedgerEntry.days), 0)).where(
            LedgerEntry.employee_id == employee_id, LedgerEntry.leave_type_id == leave_type_id
        )
    )
    return Decimal(total or 0)


async def pending_days(
    session: AsyncSession,
    employee_id: uuid.UUID,
    leave_type_id: uuid.UUID,
    *,
    excluding: uuid.UUID | None = None,
) -> Decimal:
    """Return the days of a person's requests of one type that wait for a decision."""
    query = select(func.coalesce(func.sum(LeaveRequestRow.days), 0)).where(
        LeaveRequestRow.employee_id == employee_id,
        LeaveRequestRow.leave_type_id == leave_type_id,
        LeaveRequestRow.status == RequestStatus.PENDING,
    )
    if excluding is not None:
        query = query.where(LeaveRequestRow.id != excluding)
    return Decimal(await session.scalar(query) or 0)


async def add_entry(  # noqa: PLR0913 - the ledger's columns; the optional ones by keyword
    session: AsyncSession,
    employee_id: uuid.UUID,
    leave_type_id: uuid.UUID,
    entry: NewEntry,
    *,
    ref_id: uuid.UUID | None = None,
    note: str | None = None,
) -> LedgerItem:
    """Write one ledger entry; the ledger is insert-only, so this is the only way it changes."""
    row = {
        "id": session_ids(session).new(),
        "employee_id": employee_id,
        "leave_type_id": leave_type_id,
        "entry_type": entry.entry_type,
        "days": entry.days,
        "period": entry.period,
        "ref_type": LEDGER_REF if ref_id is not None else None,
        "ref_id": ref_id,
        "note": note,
        "created_at": session_clock(session).now(),
    }
    await session.execute(insert(LedgerEntry).values(**row))
    return LedgerItem.model_validate(row)


async def check_can_see(
    session: AsyncSession, principal: Principal, employee_id: uuid.UUID
) -> None:
    """Refuse anyone but the person, their managers, HR and admins.

    Raises:
        Forbidden: If the caller may not see the person's leave.
    """
    if not await can_see_private(session, principal, employee_id):
        raise Forbidden("Only the person, their managers, HR and admins see their leave.")


# Leave types


def to_type(row: LeaveTypeRow) -> LeaveType:
    """Return the response body of a leave type."""
    return LeaveType(id=row.id, version=row.version, **{f: getattr(row, f) for f in TYPE_FIELDS})


async def list_types(session: AsyncSession) -> list[LeaveType]:
    """Return every leave type, by code; inactive ones are included and marked."""
    rows = await session.scalars(select(LeaveTypeRow).order_by(LeaveTypeRow.code))
    return [to_type(row) for row in rows]


async def type_row(session: AsyncSession, leave_type_id: uuid.UUID, pointer: str) -> LeaveTypeRow:
    """Return a leave type named in a request body.

    Raises:
        ValidationFailed: If there is no such leave type.
    """
    row = await session.get(LeaveTypeRow, leave_type_id)
    if row is None:
        raise ValidationFailed.for_field(pointer, "There is no such leave type.")
    return row


async def create_type(session: AsyncSession, body: LeaveTypeCreate) -> LeaveType:
    """Add a leave type (HR).

    Raises:
        Conflict: If the code is taken.
    """
    row = LeaveTypeRow(**body.model_dump(), active=True)
    session.add(row)
    await session.flush()
    # Read back what was stored, so days show with the column's two decimal places.
    await session.refresh(row)
    await audit.record(
        session,
        action="leave_type.created",
        entity_type="leave_type",
        entity_id=row.id,
        after={field: getattr(row, field) for field in TYPE_FIELDS},
    )
    return to_type(row)


async def update_type(
    session: AsyncSession,
    leave_type_id: uuid.UUID,
    change: LeaveTypeUpdate,
    expected_versions: frozenset[int],
) -> LeaveType:
    """Change a leave type's policy (HR); only the fields sent change.

    A new quota applies from the next accrual; credits already in the ledger stay.

    Raises:
        NotFound: If there is no such leave type.
        PreconditionFailed: If it changed since the caller read it.
    """
    row = await session.get(LeaveTypeRow, leave_type_id)
    if row is None:
        raise NotFound("There is no such leave type.")
    check_version(expected_versions, row.version)
    fields = sorted(change.model_fields_set)
    before = {field: getattr(row, field) for field in fields}
    for field in fields:
        setattr(row, field, getattr(change, field))
    old, new = audit.changed_fields(before, {field: getattr(row, field) for field in fields})
    if new:
        await session.flush()
        await session.refresh(row)
        await audit.record(
            session,
            action="leave_type.updated",
            entity_type="leave_type",
            entity_id=row.id,
            before=old,
            after=new,
        )
    return to_type(row)


# Balances and the ledger


async def balances(
    session: AsyncSession, principal: Principal, employee_id: uuid.UUID | None
) -> Balances:
    """Return someone's balance of each leave type; by default the caller's.

    Inactive types are listed only while their balance or pending days are not zero.

    Raises:
        Forbidden: If the caller may not see the person's leave.
    """
    employee = (
        await own_employee(session, principal)
        if employee_id is None
        else await _employee(session, employee_id)
    )
    await check_can_see(session, principal, employee.id)
    year = (await office_today(session, employee)).year
    sums = await _ledger_sums(session, employee.id, year)
    pending = await _pending_by_type(session, employee.id)
    items = []
    for row in await session.scalars(select(LeaveTypeRow).order_by(LeaveTypeRow.code)):
        total, accrued, used = sums.get(row.id, (Decimal(0), Decimal(0), Decimal(0)))
        waiting = pending.get(row.id, Decimal(0))
        if not row.active and not total and not waiting:
            continue
        items.append(
            Balance(
                leave_type_id=row.id,
                code=row.code,
                name=row.name,
                annual_quota=row.annual_quota,
                paid=row.paid,
                balance=total,
                pending=waiting,
                available=total - waiting,
                accrued_this_year=accrued,
                used_this_year=used,
            )
        )
    return Balances(employee_id=employee.id, year=year, items=items)


async def _ledger_sums(
    session: AsyncSession, employee_id: uuid.UUID, year: int
) -> dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]]:
    """Return, per leave type, the balance, this year's accruals and this year's net use."""
    this_year = func.left(LedgerEntry.period, 4) == f"{year:04d}"
    used = LedgerEntry.entry_type.in_([EntryType.CONSUME, EntryType.REVERSE])
    rows = await session.execute(
        select(
            LedgerEntry.leave_type_id,
            func.sum(LedgerEntry.days),
            _sum_where(and_(this_year, LedgerEntry.entry_type == EntryType.ACCRUAL)),
            _sum_where(and_(this_year, used)),
        )
        .where(LedgerEntry.employee_id == employee_id)
        .group_by(LedgerEntry.leave_type_id)
    )
    return {
        type_id: (Decimal(total), Decimal(accrued), -Decimal(net_use))
        for type_id, total, accrued, net_use in rows
    }


def _sum_where(condition: ColumnElement[bool]) -> ColumnElement[Any]:
    return func.coalesce(func.sum(LedgerEntry.days).filter(condition), 0)


async def _pending_by_type(
    session: AsyncSession, employee_id: uuid.UUID
) -> dict[uuid.UUID, Decimal]:
    rows = await session.execute(
        select(LeaveRequestRow.leave_type_id, func.sum(LeaveRequestRow.days))
        .where(
            LeaveRequestRow.employee_id == employee_id,
            LeaveRequestRow.status == RequestStatus.PENDING,
        )
        .group_by(LeaveRequestRow.leave_type_id)
    )
    return {type_id: Decimal(days) for type_id, days in rows}


async def _employee(session: AsyncSession, employee_id: uuid.UUID) -> Employee:
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise NotFound("There is no such person.")
    return employee


async def ledger_page(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    employee_id: uuid.UUID | None,
    leave_type_id: uuid.UUID | None,
    *,
    cursor: str | None,
    limit: int,
) -> tuple[list[LedgerItem], str | None]:
    """Return someone's ledger entries, newest first; by default the caller's.

    Raises:
        Forbidden: If the caller may not see the person's leave.
        InvalidCursor: If the cursor is not one this listing made.
    """
    employee_id = employee_id or (await own_employee(session, principal)).id
    await check_can_see(session, principal, employee_id)
    query = select(LedgerEntry).where(LedgerEntry.employee_id == employee_id)
    if leave_type_id is not None:
        query = query.where(LedgerEntry.leave_type_id == leave_type_id)
    if cursor is not None:
        (after,) = decode_cursor(cursor, "leave-ledger", (key_uuid,))
        query = query.where(LedgerEntry.id < after)
    rows = (await session.scalars(query.order_by(LedgerEntry.id.desc()).limit(limit + 1))).all()
    items, next_cursor = page_of(rows, limit, "leave-ledger", lambda row: (str(row.id),))
    return [LedgerItem.model_validate(row, from_attributes=True) for row in items], next_cursor


async def adjust_balance(
    session: AsyncSession, principal: Principal, body: Adjustment
) -> LedgerItem:
    """Correct someone's balance with an `adjust` entry and its reason (HR).

    Raises:
        ValidationFailed: If the person or leave type does not exist.
        Forbidden: If HR tries to adjust their own balance.
        InsufficientBalance: If taking days away would leave less than the pending requests
            need, for a type that may not go below zero.
    """
    employee = await session.get(Employee, body.employee_id)
    if employee is None:
        raise ValidationFailed.for_field("/body/employee_id", "There is no such person.")
    if employee.id == principal.employee_id:
        raise Forbidden("Nobody adjusts their own balance; ask another HR colleague.")
    leave_type = await type_row(session, body.leave_type_id, "/body/leave_type_id")
    await lock_balance(session, employee.id)
    balance = await balance_of(session, employee.id, leave_type.id)
    waiting = await pending_days(session, employee.id, leave_type.id)
    if not can_adjust(Policy.of(leave_type), balance, waiting, body.days):
        raise InsufficientBalance(
            f"The balance is {balance} with {waiting} days pending; it cannot lose {-body.days}."
        )
    today = await office_today(session, employee)
    # Written in HR's own name: the ledger's policy lets HR add adjustments and nothing else.
    item = await add_entry(
        session, employee.id, leave_type.id, adjustment_entry(body.days, today), note=body.note
    )
    await audit.record(
        session,
        action="leave_balance.adjusted",
        entity_type="employee",
        entity_id=employee.id,
        before={"balance": balance},
        after={
            "leave_type": leave_type.code,
            "days": body.days,
            "balance": balance + body.days,
            "note": body.note,
        },
    )
    return item


# The public availability


def to_absence(row: Availability, cards: dict[uuid.UUID, Any]) -> Absence:
    """Return the public view of one absence."""
    return Absence(
        employee=cards[row.employee_id],
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        half_day_start=row.half_day_start,
        half_day_end=row.half_day_end,
        status=row.status,
    )


async def absences(
    session: AsyncSession,
    people: Iterable[uuid.UUID] | None,
    start: date,
    end: date,
    *,
    department_id: uuid.UUID | None = None,
) -> list[Absence]:
    """Return the absences that touch a range of dates, from the public availability.

    Args:
        session: Any signed-in session; everyone may read the availability.
        people: Only these people; everyone when `None`.
        start: The first date.
        end: The last date.
        department_id: Only people of this department.

    Returns:
        The absences, by first date, then name.
    """
    query = (
        select(Availability)
        .join(Employee, Employee.id == Availability.employee_id)
        .where(Availability.starts_on <= end, Availability.ends_on >= start)
        .order_by(
            Availability.starts_on,
            Employee.first_name,
            Employee.last_name,
            Availability.employee_id,
        )
        .limit(MAX_ABSENCES)
    )
    if people is not None:
        query = query.where(Availability.employee_id.in_(list(people)))
    if department_id is not None:
        query = query.where(Employee.department_id == department_id)
    rows = (await session.scalars(query)).all()
    cards = await load_cards(session, {row.employee_id for row in rows})
    return [to_absence(row, cards) for row in rows]


async def who_is_out(
    session: AsyncSession,
    principal: Principal,
    start: date | None,
    end: date | None,
    department_id: uuid.UUID | None,
) -> list[Absence]:
    """Return who is out between two dates (today by default), company-wide or in a department."""
    today = await _today_of(session, principal)
    start = start or today
    end = end or start
    _check_range(start, end, MAX_WHO_IS_OUT_DAYS)
    return await absences(session, None, start, end, department_id=department_id)


async def team_calendar(
    session: AsyncSession,
    principal: Principal,
    manager_id: uuid.UUID | None,
    start: date | None,
    end: date | None,
) -> TeamCalendar:
    """Return a team's absences between two dates; by default the caller's team this month.

    A team is a manager and their direct reports. Without `manager_id`, it is the caller's own
    team when they manage people, else the team they belong to. Everyone may see any team: it
    shows only the public availability.
    """
    manager_id = manager_id or await _default_team(session, principal)
    if manager_id is None or await session.get(Employee, manager_id) is None:
        raise NotFound("There is no such team.")
    today = await _today_of(session, principal)
    start = start or today.replace(day=1)
    end = end or (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    _check_range(start, end, MAX_CALENDAR_DAYS)
    members = await _team(session, manager_id)
    cards = await load_cards(session, members)
    ordered = sorted(cards.values(), key=lambda card: (card.id != manager_id, card.name, card.id))
    return TeamCalendar(
        manager_id=manager_id,
        start=start,
        end=end,
        members=ordered,
        absences=await absences(session, members, start, end),
    )


async def _team(session: AsyncSession, manager_id: uuid.UUID) -> list[uuid.UUID]:
    reports = await session.scalars(
        select(Employee.id).where(
            Employee.manager_id == manager_id, Employee.status != EmployeeStatus.EXITED
        )
    )
    return [manager_id, *reports]


async def _default_team(session: AsyncSession, principal: Principal) -> uuid.UUID | None:
    if principal.employee_id is None:
        return None
    manages = await session.scalar(
        select(Employee.id).where(Employee.manager_id == principal.employee_id).limit(1)
    )
    if manages is not None:
        return principal.employee_id
    me = await session.get(Employee, principal.employee_id)
    return me.manager_id if me is not None else None


async def _today_of(session: AsyncSession, principal: Principal) -> date:
    me = await session.get(Employee, principal.employee_id) if principal.employee_id else None
    return await office_today(session, me) if me is not None else session_clock(session).today()


def _check_range(start: date, end: date, longest: int) -> None:
    if end < start:
        raise ValidationFailed.for_field("/query/to", "The end must not be before the start.")
    if (end - start).days >= longest:
        raise ValidationFailed.for_field("/query/to", f"Ask for at most {longest} days at a time.")


def teammates(employee: Employee) -> list[ColumnElement[bool]]:
    """Return the conditions that pick a person's teammates, without the person.

    The team is their manager and the manager's other reports; for someone without a manager,
    their own direct reports.
    """
    if employee.manager_id is None:
        team = Employee.manager_id == employee.id
    else:
        team = or_(Employee.manager_id == employee.manager_id, Employee.id == employee.manager_id)
    return [team, Employee.id != employee.id, Employee.status != EmployeeStatus.EXITED]
