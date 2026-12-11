"""Half-day slots and working days: counted the same way for any range and any holidays."""

from datetime import date, timedelta

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from verve.core.workdays import (
    HALF_DAY,
    Half,
    InvalidRangeError,
    dates_between,
    is_weekend,
    ranges_overlap,
    slot,
    slot_day,
    slot_range,
    working_days,
)

DATES = st.dates(min_value=date(2000, 1, 1), max_value=date(2099, 12, 31))
HALVES = st.sampled_from(list(Half))


@st.composite
def leave_ranges(draw: st.DrawFn) -> tuple[date, Half, date, Half]:
    """A valid range of up to sixty days, with any halves at its ends."""
    start = draw(DATES)
    end = start + timedelta(days=draw(st.integers(min_value=0, max_value=60)))
    start_half, end_half = draw(HALVES), draw(HALVES)
    assume(slot(start, start_half) <= slot(end, end_half))
    return start, start_half, end, end_half


@given(day=DATES, half=HALVES)
def test_a_slot_names_one_half_of_one_day(day: date, half: Half) -> None:
    assert slot_day(slot(day, half)) == (day, half)
    assert slot(day, Half.SECOND) == slot(day, Half.FIRST) + 1
    assert slot(day + timedelta(days=1), Half.FIRST) == slot(day, Half.SECOND) + 1


@given(leave=leave_ranges(), data=st.data())
def test_working_days_split_the_range_into_work_holidays_and_weekends(
    leave: tuple[date, Half, date, Half], data: st.DataObject
) -> None:
    start, start_half, end, end_half = leave
    calendar = list(dates_between(start, end))
    holidays = set(data.draw(st.lists(st.sampled_from(calendar), max_size=5)))

    counted = working_days(start, start_half, end, end_half, holidays)

    assert (
        sorted(counted.working_dates + counted.holidays_skipped + counted.weekends_skipped)
        == calendar
    )
    assert not any(is_weekend(day) or day in holidays for day in counted.working_dates)
    assert all(is_weekend(day) for day in counted.weekends_skipped)
    assert counted.half_dates <= {start, end} & set(counted.working_dates)
    assert counted.days == len(counted.working_dates) - HALF_DAY * len(counted.half_dates)
    assert counted.days == sum(counted.portion(day) for day in calendar)


@given(leave=leave_ranges())
def test_whole_days_without_holidays_count_every_weekday(
    leave: tuple[date, Half, date, Half],
) -> None:
    start, _, end, _ = leave

    counted = working_days(start, Half.FIRST, end, Half.SECOND, ())

    assert counted.days == sum(1 for day in dates_between(start, end) if not is_weekend(day))
    assert counted.half_dates == frozenset()


@given(one=leave_ranges(), other=leave_ranges())
def test_two_ranges_overlap_exactly_when_they_share_a_half_day(
    one: tuple[date, Half, date, Half], other: tuple[date, Half, date, Half]
) -> None:
    first, second = slot_range(*one), slot_range(*other)

    shared = set(range(*first)) & set(range(*second))

    assert ranges_overlap(first, second) == bool(shared) == ranges_overlap(second, first)


@given(day=DATES)
def test_the_two_halves_of_one_day_never_overlap(day: date) -> None:
    morning = slot_range(day, Half.FIRST, day, Half.FIRST)
    afternoon = slot_range(day, Half.SECOND, day, Half.SECOND)

    assert not ranges_overlap(morning, afternoon)
    assert ranges_overlap(morning, slot_range(day, Half.FIRST, day, Half.SECOND))


@given(day=DATES, days=st.integers(min_value=1, max_value=30), start_half=HALVES, end_half=HALVES)
def test_a_range_that_ends_before_it_starts_is_refused(
    day: date, days: int, start_half: Half, end_half: Half
) -> None:
    later = day + timedelta(days=days)

    with pytest.raises(InvalidRangeError):
        slot_range(later, start_half, day, end_half)
