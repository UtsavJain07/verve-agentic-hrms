"""The leave ledger's periodic work: monthly accrual and the year-end expiry.

Both run as the system from background jobs and are idempotent per period: the ledger has a
unique index on (person, leave type, period) for accrual and for expiry entries, and every
insert skips rows that already exist. A job that runs late, twice, or on two workers at once
therefore writes each entry exactly once.
"""

import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, session_ids
from verve.modules.leave.ledger import NewEntry, Policy, accrual_for, expiry_entry
from verve.modules.leave.models import EntryType, LeaveLock, LeaveType, LedgerEntry
from verve.modules.org.models import Employee

# The partial unique indexes that make each periodic entry unique per period.
ONE_PER_PERIOD = ("employee_id", "leave_type_id", "period")


async def accrue_month(session: AsyncSession, month: date) -> int:
    """Credit everyone's accrual for the month of `month`, once.

    Monthly types credit a twelfth of the quota (prorated for joiners); upfront types credit the
    year's quota the first time the job runs in a year after the person joined.

    Args:
        session: A session in a `system` context.
        month: Any date of the month to accrue.

    Returns:
        How many entries were written; 0 when the month was already accrued.
    """
    types = (await session.scalars(select(LeaveType).where(LeaveType.active))).all()
    people = (
        await session.execute(select(Employee.id, Employee.join_date, Employee.exit_date))
    ).all()
    rows = [
        _row(session, person_id, leave_type.id, entry)
        for person_id, joined_on, left_on in people
        for leave_type in types
        if (entry := accrual_for(Policy.of(leave_type), month, joined_on, left_on)) is not None
    ]
    return await _insert_once(session, rows, EntryType.ACCRUAL)


async def close_year(session: AsyncSession, year: int) -> int:
    """Expire, for everyone and every leave type, the balance of `year` above the carry-forward cap.

    The balance counted is that of the entries of `year` and earlier, so leave already planned
    for the next year does not change what expires. Every balance is locked while the job runs,
    so no request or decision changes a balance between its sum and its expiry.

    Args:
        session: A session in a `system` context.
        year: The year that ended.

    Returns:
        How many expiry entries were written; 0 when the year was already closed.
    """
    # Locked in one statement, in key order, like every other path that takes these locks.
    await session.execute(
        select(LeaveLock.employee_id).order_by(LeaveLock.employee_id).with_for_update()
    )
    policies = {row.id: Policy.of(row) for row in await session.scalars(select(LeaveType))}
    sums = (
        await session.execute(
            select(LedgerEntry.employee_id, LedgerEntry.leave_type_id, func.sum(LedgerEntry.days))
            .where(func.left(LedgerEntry.period, 4) <= f"{year:04d}")
            .group_by(LedgerEntry.employee_id, LedgerEntry.leave_type_id)
        )
    ).all()
    rows = [
        _row(session, person_id, type_id, entry)
        for person_id, type_id, balance in sums
        if (entry := expiry_entry(policies[type_id], Decimal(balance), year)) is not None
    ]
    return await _insert_once(session, rows, EntryType.EXPIRE)


def _row(
    session: AsyncSession, employee_id: uuid.UUID, leave_type_id: uuid.UUID, entry: NewEntry
) -> dict[str, Any]:
    return {
        "id": session_ids(session).new(),
        "employee_id": employee_id,
        "leave_type_id": leave_type_id,
        "entry_type": entry.entry_type,
        "days": entry.days,
        "period": entry.period,
        "ref_type": None,
        "ref_id": None,
        "note": None,
        "created_at": session_clock(session).now(),
    }


async def _insert_once(
    session: AsyncSession, rows: Sequence[dict[str, Any]], entry_type: EntryType
) -> int:
    """Insert entries, skipping any whose person, type and period already have one."""
    if not rows:
        return 0
    statement = (
        pg_insert(LedgerEntry)
        .on_conflict_do_nothing(
            index_elements=list(ONE_PER_PERIOD),
            index_where=text(f"entry_type = '{entry_type.value}'"),
        )
        .returning(LedgerEntry.id)
    )
    written = await session.scalars(statement, list(rows))
    return len(written.all())
