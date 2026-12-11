"""Half-day slots and working days: the arithmetic of leave, as pure functions.

A day has two halves, and leave is counted in half-day slots numbered from 2000-01-01:
slot = days since 2000-01-01 x 2, plus 1 for the second half. A request from a start date and
half to an end date and half takes the half-open range of slots
`[slot(start, start_half), slot(end, end_half) + 1)`. Two requests overlap exactly when their
ranges intersect, so a first-half and a second-half request on the same date do not. The
database computes the same range for its overlap constraint.

Working days skip weekends (Saturday and Sunday) and the holidays of the person's office.
Optional holidays are not passed in here: until people can choose them, they are working days.
"""

from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final


class Half(StrEnum):
    """A half of a working day."""

    FIRST = "first"
    SECOND = "second"


SLOT_EPOCH: Final = date(2000, 1, 1)
SLOTS_PER_DAY: Final = 2
# date.weekday(): Monday is 0, Saturday 5 and Sunday 6.
WEEKEND_DAYS: Final = frozenset({5, 6})
HALF_DAY: Final = Decimal("0.5")
ONE_DAY: Final = timedelta(days=1)
# The second half of a working day starts after lunch.
HALF_DAY_BOUNDARY: Final = time(13, 0)


class InvalidRangeError(ValueError):
    """The end of a range comes before its start."""


def slot(day: date, half: Half) -> int:
    """Return the number of the half-day slot `half` of `day`."""
    offset = 1 if half is Half.SECOND else 0
    return (day - SLOT_EPOCH).days * SLOTS_PER_DAY + offset


def slot_day(number: int) -> tuple[date, Half]:
    """Return the date and half of slot `number`; the inverse of `slot`."""
    days, offset = divmod(number, SLOTS_PER_DAY)
    return SLOT_EPOCH + timedelta(days=days), Half.SECOND if offset else Half.FIRST


def half_of(moment: time) -> Half:
    """Return the half of the working day a local time of day falls in."""
    return Half.FIRST if moment < HALF_DAY_BOUNDARY else Half.SECOND


def slot_range(start: date, start_half: Half, end: date, end_half: Half) -> tuple[int, int]:
    """Return the half-open slot range `[first, last + 1)` of a request.

    Raises:
        InvalidRangeError: If the end comes before the start, such as the second half of a day
            to the first half of the same day.
    """
    first, last = slot(start, start_half), slot(end, end_half)
    if last < first:
        raise InvalidRangeError("The leave must end on or after the half-day it starts.")
    return first, last + 1


def ranges_overlap(one: tuple[int, int], other: tuple[int, int]) -> bool:
    """Return whether two half-open slot ranges share a slot."""
    return one[0] < other[1] and other[0] < one[1]


def is_weekend(day: date) -> bool:
    """Return whether `day` is a Saturday or a Sunday."""
    return day.weekday() in WEEKEND_DAYS


def dates_between(start: date, end: date) -> Iterator[date]:
    """Yield every date from `start` to `end`, both included."""
    day = start
    while day <= end:
        yield day
        day += ONE_DAY


@dataclass(frozen=True, slots=True)
class WorkingDays:
    """What a leave range costs, day by day.

    Attributes:
        days: Working days taken; each half day counts 0.5.
        working_dates: The working dates the range takes, in order.
        half_dates: The working dates of which only one half is taken.
        holidays_skipped: Holidays inside the range, not counted.
        weekends_skipped: Weekend dates inside the range, not counted.
    """

    days: Decimal
    working_dates: tuple[date, ...]
    half_dates: frozenset[date]
    holidays_skipped: tuple[date, ...]
    weekends_skipped: tuple[date, ...]

    def portion(self, day: date) -> Decimal:
        """Return how much of `day` the range takes: 0, 0.5 or 1."""
        if day not in self.working_dates:
            return Decimal(0)
        return HALF_DAY if day in self.half_dates else Decimal(1)


def working_days(
    start: date, start_half: Half, end: date, end_half: Half, holidays: Collection[date]
) -> WorkingDays:
    """Count the working days a leave range takes, skipping weekends and holidays.

    Args:
        start: The first date.
        start_half: The half of the first date the leave starts with.
        end: The last date.
        end_half: The half of the last date the leave ends with.
        holidays: The holidays of the person's office that count as days off.

    Returns:
        The days taken and the dates behind them.

    Raises:
        InvalidRangeError: If the end comes before the start.
    """
    first, after_last = slot_range(start, start_half, end, end_half)
    working: list[date] = []
    halves: set[date] = set()
    skipped_holidays: list[date] = []
    skipped_weekends: list[date] = []
    for day in dates_between(start, end):
        if is_weekend(day):
            skipped_weekends.append(day)
            continue
        if day in holidays:
            skipped_holidays.append(day)
            continue
        taken = sum(1 for half in Half if first <= slot(day, half) < after_last)
        working.append(day)
        if taken == 1:
            halves.add(day)
    days = Decimal(len(working)) - HALF_DAY * len(halves)
    return WorkingDays(
        days=days,
        working_dates=tuple(working),
        half_dates=frozenset(halves),
        holidays_skipped=tuple(skipped_holidays),
        weekends_skipped=tuple(skipped_weekends),
    )


NOTHING_TAKEN: Final = WorkingDays(
    days=Decimal(0),
    working_dates=(),
    half_dates=frozenset(),
    holidays_skipped=(),
    weekends_skipped=(),
)


def working_days_until(  # noqa: PLR0913 - a range, then the moment and holidays by keyword
    start: date,
    start_half: Half,
    end: date,
    end_half: Half,
    *,
    now: int,
    holidays: Collection[date],
) -> WorkingDays:
    """Count the working days of a leave range taken by the half-day slot `now`, inclusive.

    Leave has started only once this is more than zero: leave that begins on a weekend or a
    holiday has not started before its first working half-day begins.

    Args:
        start: The first date of the leave.
        start_half: The half of the first date the leave starts with.
        end: The last date of the leave.
        end_half: The half of the last date the leave ends with.
        now: The current half-day slot.
        holidays: The holidays of the person's office that count as days off.

    Returns:
        Nothing before the leave's first slot, all of it after its last.

    Raises:
        InvalidRangeError: If the end comes before the start.
    """
    first, after_last = slot_range(start, start_half, end, end_half)
    if now < first:
        return NOTHING_TAKEN
    last_day, last_half = slot_day(min(now, after_last - 1))
    return working_days(start, start_half, last_day, last_half, holidays)
