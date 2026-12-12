"""A person's month in days: working days, days within employment, and loss of pay.

October 2026 has 21 working days here (weekdays less a holiday on the 2nd). Computing on the
26th, 16 of them are past (the 1st, 5th-9th, 12th-16th and 19th-23rd) and 5 are to come.
"""

from collections.abc import Collection, Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

from verve.core.workdays import dates_between, is_weekend
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.types import AttendanceSummary, Period
from verve.modules.payroll.rules import LossOfPay, Rules, read_rules_file
from verve.modules.time.models import AttendanceStatus

RULES: Final = read_rules_file(
    Path(__file__).resolve().parents[1] / "fixtures" / "payroll_rules" / "FY2026-27.yaml"
)
OCTOBER: Final = Period(2026, 10)
HOLIDAY: Final = date(2026, 10, 2)
WORKING: Final = tuple(
    day
    for day in dates_between(OCTOBER.start, OCTOBER.end)
    if not is_weekend(day) and day != HOLIDAY
)
AS_OF: Final = date(2026, 10, 26)
PAST: Final = tuple(day for day in WORKING if day < AS_OF)
LONG_AGO: Final = date(2024, 1, 1)
PRESENT: Final = AttendanceStatus.PRESENT


def every_day(status: AttendanceStatus | str = PRESENT) -> dict[date, AttendanceStatus | str]:
    return dict.fromkeys(PAST, status)


def summarise(
    *,
    attendance: Mapping[date, AttendanceStatus | str] | None = None,
    unpaid: Mapping[date, str] | None = None,
    leave: Collection[date] = (),
    join: date = LONG_AGO,
    exit_on: date | None = None,
    working: Collection[date] = WORKING,
    rules: Rules = RULES,
) -> AttendanceSummary:
    unpaid_leave = {day: Decimal(days) for day, days in (unpaid or {}).items()}
    return summarise_attendance(
        period=OCTOBER,
        as_of=AS_OF,
        join_date=join,
        exit_date=exit_on,
        working_dates=working,
        attendance=every_day() if attendance is None else attendance,
        unpaid_leave=unpaid_leave,
        leave_dates=set(leave) | set(unpaid_leave),
        rules=rules,
    )


def test_a_month_present_every_past_day_loses_nothing() -> None:
    summary = summarise()

    assert summary.working_dates == WORKING
    assert summary.eligible_dates == WORKING
    assert (summary.working_days, summary.eligible_days) == (Decimal(21), Decimal(21))
    assert (summary.lop_days, summary.raw_lop_days, summary.paid_days) == (0, 0, 21)
    assert summary.lop_by_date == ()
    assert summary.outside_employment_records == 0
    assert summary.zero_working_days is False


def test_past_days_without_attendance_are_lost_and_days_to_come_are_not() -> None:
    summary = summarise(attendance={})

    assert summary.lop_days == Decimal(16)
    assert summary.raw_lop_days == Decimal(16)
    assert summary.paid_days == Decimal(5)
    assert summary.lop_by_date == tuple((day, Decimal(1)) for day in PAST)


def test_absence_without_leave_counts_only_where_the_rules_say_so() -> None:
    lenient = RULES.model_copy(
        update={"lop": LossOfPay(basis="working_days", absent_without_leave=False)}
    )

    assert summarise(attendance={}, rules=lenient).lop_days == Decimal(0)


def test_an_absent_day_is_lost_whether_its_status_is_an_enum_or_text() -> None:
    marked = every_day() | {date(2026, 10, 5): AttendanceStatus.ABSENT, date(2026, 10, 6): "absent"}

    summary = summarise(attendance=marked)

    assert summary.lop_by_date == ((date(2026, 10, 5), Decimal(1)), (date(2026, 10, 6), Decimal(1)))


def test_half_days_and_days_to_regularise_are_not_lost() -> None:
    marked = every_day() | {
        date(2026, 10, 5): AttendanceStatus.HALF_DAY,
        date(2026, 10, 6): AttendanceStatus.NEEDS_REGULARISATION,
        date(2026, 10, 7): AttendanceStatus.WFH,
    }

    assert summarise(attendance=marked).lop_days == Decimal(0)


def test_unpaid_leave_counts_by_the_day_or_half_wherever_it_falls_in_the_month() -> None:
    summary = summarise(unpaid={date(2026, 10, 7): "0.5", date(2026, 10, 28): "1"})

    assert summary.lop_by_date == (
        (date(2026, 10, 7), Decimal("0.5")),
        (date(2026, 10, 28), Decimal(1)),
    )
    assert summary.lop_days == Decimal("1.5")
    assert summary.paid_days == Decimal("19.5")


def test_paid_leave_covers_a_day_without_attendance() -> None:
    attendance = every_day()
    del attendance[date(2026, 10, 8)]

    assert summarise(attendance=attendance, leave=[date(2026, 10, 8)]).lop_days == Decimal(0)


def test_unpaid_leave_on_a_weekend_or_holiday_is_not_lost() -> None:
    summary = summarise(unpaid={date(2026, 10, 10): "1", HOLIDAY: "1"})

    assert summary.lop_days == Decimal(0)


def test_a_joiner_is_eligible_from_their_first_day() -> None:
    joined = date(2026, 10, 12)

    summary = summarise(attendance=every_day(), join=joined)

    assert summary.eligible_dates == tuple(day for day in WORKING if day >= joined)
    assert summary.eligible_days == Decimal(15)
    assert summary.lop_days == Decimal(0)
    # Their present rows before the 12th are records outside their employment.
    assert summary.outside_employment_records == 6


def test_a_leaver_is_eligible_to_their_last_day() -> None:
    left = date(2026, 10, 15)
    attendance = {day: PRESENT for day in PAST if day <= left}

    summary = summarise(attendance=attendance, exit_on=left)

    assert summary.eligible_days == Decimal(10)
    assert summary.lop_days == Decimal(0)
    assert summary.outside_employment_records == 0


def test_records_outside_employment_count_once_a_date_and_only_in_the_month() -> None:
    joined = date(2026, 10, 12)
    before = date(2026, 10, 9)
    attendance = {day: PRESENT for day in PAST if day >= joined} | {
        before: AttendanceStatus.ABSENT,
        date(2026, 9, 30): PRESENT,
    }

    summary = summarise(attendance=attendance, leave=[before], join=joined)

    assert summary.outside_employment_records == 1


def test_a_month_without_working_days_is_prorated_over_calendar_days_with_no_loss() -> None:
    summary = summarise(attendance={}, working=())

    assert summary.zero_working_days is True
    assert summary.working_days == Decimal(31)
    assert summary.eligible_days == Decimal(31)
    assert summary.lop_days == Decimal(0)
    assert summary.paid_days == Decimal(31)


def test_a_joiner_in_a_month_without_working_days_is_paid_their_calendar_days() -> None:
    summary = summarise(attendance={}, working=(), join=date(2026, 10, 12))

    assert summary.eligible_days == Decimal(20)
    assert summary.paid_days == Decimal(20)


def test_working_dates_outside_the_month_are_ignored() -> None:
    summary = summarise(working=(date(2026, 9, 30), *WORKING, date(2026, 11, 2)))

    assert summary.working_dates == WORKING


def test_a_date_never_loses_more_than_a_day_but_the_raw_count_keeps_the_excess() -> None:
    summary = summarise(unpaid={date(2026, 10, 5): "2"})

    assert summary.raw_lop_days == Decimal(2)
    assert summary.lop_by_date == ((date(2026, 10, 5), Decimal(1)),)
    assert summary.lop_days == Decimal(1)


def test_a_negative_unpaid_amount_loses_nothing() -> None:
    assert summarise(unpaid={date(2026, 10, 5): "-1"}).lop_days == Decimal(0)
