"""A person's month in days: working days, the days within their employment, and loss of pay.

Pay is prorated over the month's working days at the person's office: weekdays that are not
holidays (optional holidays count as working days; the caller works the dates out with
`core.workdays`). Eligible days are the working days within their employment. Loss of pay is
approved unpaid leave on an eligible day (a whole or a half day) plus, where the rules count it,
an eligible day before the compute date with no attendance, or an `absent` one, and no approved
leave of any kind. Half days worked, days waiting for regularisation, weekends and holidays are
never loss of pay. A month with no working day at the office is prorated over calendar days,
with no loss of pay.
"""

from collections.abc import Collection, Mapping
from datetime import date
from decimal import Decimal

from verve.core.workdays import dates_between
from verve.modules.payroll.engine.money import ONE, ZERO, exact
from verve.modules.payroll.engine.types import AttendanceSummary, Period
from verve.modules.payroll.rules import Rules
from verve.modules.time.models import AttendanceStatus


@exact
def summarise_attendance(  # noqa: PLR0913 - keyword-only, one per kind of record
    *,
    period: Period,
    as_of: date,
    join_date: date,
    exit_date: date | None,
    working_dates: Collection[date],
    attendance: Mapping[date, AttendanceStatus],
    unpaid_leave: Mapping[date, Decimal],
    leave_dates: Collection[date],
    rules: Rules,
) -> AttendanceSummary:
    """Count a person's month: the days pay is prorated over, and the loss of pay.

    Args:
        period: The month.
        as_of: The compute date; from it on, no day counts as absent.
        join_date: The person's first working day.
        exit_date: Their last working day, if known.
        working_dates: The working dates at their office; dates outside `period` are ignored.
        attendance: Their attendance status by date.
        unpaid_leave: Approved unpaid leave by date: 1 for a whole day, 0.5 for a half.
        leave_dates: Dates with approved leave of any type.
        rules: The rules.

    Returns:
        The summary.
    """

    def employed(day: date) -> bool:
        return join_date <= day and (exit_date is None or day <= exit_date)

    working = tuple(sorted({day for day in working_dates if period.contains(day)}))
    zero_working_days = not working
    if zero_working_days:
        working = tuple(dates_between(period.start, period.end))
    eligible = tuple(day for day in working if employed(day))
    lop: list[tuple[date, Decimal]] = []
    raw = ZERO
    if not zero_working_days:
        for day in eligible:
            lost = _lost(
                day,
                as_of=as_of,
                attendance=attendance,
                unpaid_leave=unpaid_leave,
                leave_dates=leave_dates,
                rules=rules,
            )
            if lost > ZERO:
                raw += lost
                lop.append((day, min(lost, ONE)))
    lop_days = sum((days for _, days in lop), ZERO)
    records = {*attendance, *unpaid_leave, *leave_dates}
    outside = sum(1 for day in records if period.contains(day) and not employed(day))
    return AttendanceSummary(
        working_dates=working,
        eligible_dates=eligible,
        lop_by_date=tuple(lop),
        lop_days=lop_days,
        raw_lop_days=raw,
        paid_days=Decimal(len(eligible)) - lop_days,
        outside_employment_records=outside,
        zero_working_days=zero_working_days,
    )


def _lost(  # noqa: PLR0913 - one day, and the records that decide it
    day: date,
    *,
    as_of: date,
    attendance: Mapping[date, AttendanceStatus],
    unpaid_leave: Mapping[date, Decimal],
    leave_dates: Collection[date],
    rules: Rules,
) -> Decimal:
    """Return the pay lost on an eligible day: unpaid leave, or a day absent without leave."""
    unpaid = max(unpaid_leave.get(day, ZERO), ZERO)
    if unpaid > ZERO or day in leave_dates:
        return unpaid
    if not rules.lop.absent_without_leave or day >= as_of:
        return ZERO
    status = attendance.get(day)
    return ONE if status is None or status == AttendanceStatus.ABSENT else ZERO
