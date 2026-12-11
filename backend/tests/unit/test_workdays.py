"""Working days taken by a moment: when leave has started, and how much of it is used up."""

from collections.abc import Collection
from datetime import date
from decimal import Decimal
from typing import Final

import pytest

from verve.core.workdays import (
    NOTHING_TAKEN,
    Half,
    InvalidRangeError,
    slot,
    working_days,
    working_days_until,
)

FRIDAY: Final = date(2026, 12, 4)
SATURDAY: Final = date(2026, 12, 5)
SUNDAY: Final = date(2026, 12, 6)
MONDAY: Final = date(2026, 12, 7)
TUESDAY: Final = date(2026, 12, 8)
WEDNESDAY: Final = date(2026, 12, 9)
HOLIDAY: Final = date(2026, 11, 9)
DAY_AFTER_HOLIDAY: Final = date(2026, 11, 10)


def taken_by(
    start: date, end: date, now: tuple[date, Half], holidays: Collection[date] = ()
) -> Decimal:
    """The working days of whole-day leave from `start` to `end` taken by the half-day `now`."""
    return working_days_until(
        start, Half.FIRST, end, Half.SECOND, now=slot(*now), holidays=holidays
    ).days


@pytest.mark.parametrize(
    ("now", "days"),
    [
        pytest.param((FRIDAY, Half.SECOND), Decimal(0), id="the-day-before"),
        pytest.param((SATURDAY, Half.FIRST), Decimal(0), id="saturday"),
        pytest.param((SUNDAY, Half.SECOND), Decimal(0), id="sunday-afternoon"),
        pytest.param((MONDAY, Half.FIRST), Decimal("0.5"), id="first-working-half-day"),
        pytest.param((MONDAY, Half.SECOND), Decimal(1), id="monday-afternoon"),
        pytest.param((TUESDAY, Half.SECOND), Decimal(2), id="last-half-day"),
        pytest.param((WEDNESDAY, Half.FIRST), Decimal(2), id="after-the-end"),
    ],
)
def test_leave_from_a_saturday_is_taken_from_its_first_working_half_day(
    now: tuple[date, Half], days: Decimal
) -> None:
    assert taken_by(SATURDAY, TUESDAY, now) == days


@pytest.mark.parametrize(
    ("now", "days"),
    [
        pytest.param((HOLIDAY, Half.FIRST), Decimal(0), id="holiday-morning"),
        pytest.param((HOLIDAY, Half.SECOND), Decimal(0), id="holiday-afternoon"),
        pytest.param((DAY_AFTER_HOLIDAY, Half.FIRST), Decimal("0.5"), id="next-working-day"),
    ],
)
def test_leave_from_a_holiday_is_taken_from_its_first_working_half_day(
    now: tuple[date, Half], days: Decimal
) -> None:
    assert taken_by(HOLIDAY, DAY_AFTER_HOLIDAY, now, {HOLIDAY}) == days


def test_leave_from_an_afternoon_is_not_taken_that_morning() -> None:
    def taken(half: Half) -> Decimal:
        return working_days_until(
            MONDAY, Half.SECOND, TUESDAY, Half.SECOND, now=slot(MONDAY, half), holidays=()
        ).days

    assert (taken(Half.FIRST), taken(Half.SECOND)) == (Decimal(0), Decimal("0.5"))


def test_what_is_taken_is_the_leave_cut_short_at_the_current_half_day() -> None:
    now = slot(TUESDAY, Half.FIRST)

    taken = working_days_until(SATURDAY, Half.FIRST, WEDNESDAY, Half.SECOND, now=now, holidays=())

    assert taken == working_days(SATURDAY, Half.FIRST, TUESDAY, Half.FIRST, ())
    assert (taken.days, taken.half_dates) == (Decimal("1.5"), frozenset({TUESDAY}))


def test_nothing_is_taken_before_the_leave_begins() -> None:
    now = slot(FRIDAY, Half.FIRST)

    taken = working_days_until(MONDAY, Half.FIRST, TUESDAY, Half.SECOND, now=now, holidays=())

    assert taken is NOTHING_TAKEN


def test_a_range_that_ends_before_it_starts_is_refused() -> None:
    with pytest.raises(InvalidRangeError):
        working_days_until(
            TUESDAY, Half.FIRST, MONDAY, Half.SECOND, now=slot(MONDAY, Half.FIRST), holidays=()
        )
