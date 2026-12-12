"""A month's working dates at an office, which pay is prorated over."""

from datetime import date

from verve.modules.payroll.inputs import working_dates_of
from verve.modules.payroll.periods import Month


def test_working_dates_leave_out_weekends_and_days_off() -> None:
    october = working_dates_of(Month(2026, 10), {date(2026, 10, 2), date(2026, 10, 20)})

    assert len(october) == 20
    assert october[0] == date(2026, 10, 1)
    assert october[-1] == date(2026, 10, 30)
    assert all(day.weekday() < 5 for day in october)
    assert date(2026, 10, 2) not in october
    assert date(2026, 10, 20) not in october


def test_days_off_outside_the_month_or_on_a_weekend_change_nothing() -> None:
    plain = working_dates_of(Month(2027, 2), ())

    assert working_dates_of(Month(2027, 2), {date(2027, 3, 1), date(2027, 2, 6)}) == plain
    assert len(plain) == 20
