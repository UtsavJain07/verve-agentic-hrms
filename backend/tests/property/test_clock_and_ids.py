"""Properties of the frozen clock and of UUIDv7 ids, over many anchors, seeds and streams."""

import random
import uuid
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from testkit import StoppedClock
from verve.core.clock import COMPANY_TZ, FrozenClock, unix_ms
from verve.core.config import AppProfile, Settings
from verve.core.ids import IdFactory, ids_from_settings

anchors = st.dates(min_value=date(2000, 1, 1), max_value=date(2100, 12, 31))
steps = st.timedeltas(min_value=timedelta(microseconds=1), max_value=timedelta(days=1))
streams = st.text(min_size=1, max_size=12)
seeds = st.integers(min_value=0, max_value=2**32)


def frozen_settings(anchor: date) -> Settings:
    return Settings(_env_file=None, app_profile=AppProfile.TEST, app_anchor_date=anchor)


@given(anchor=anchors, step=steps, calls=st.integers(min_value=1, max_value=100))
def test_frozen_time_starts_at_ten_and_moves_by_exactly_one_step(
    anchor: date, step: timedelta, calls: int
) -> None:
    clock = FrozenClock(anchor, step=step)

    instants = [clock.now() for _ in range(calls)]

    assert instants[0] == datetime.combine(anchor, time(10), tzinfo=COMPANY_TZ)
    assert all(instant.tzinfo is UTC for instant in instants)
    assert all(later - earlier == step for earlier, later in pairwise(instants))


@given(anchor=anchors, calls=st.integers(min_value=1, max_value=50))
def test_frozen_clocks_with_the_same_anchor_agree(anchor: date, calls: int) -> None:
    first, second = FrozenClock(anchor), FrozenClock(anchor)

    assert [first.now() for _ in range(calls)] == [second.now() for _ in range(calls)]


@given(
    anchor=anchors,
    delays=st.lists(st.timedeltas(min_value=timedelta(0), max_value=timedelta(days=400))),
)
def test_today_is_the_company_date_of_the_next_instant(
    anchor: date, delays: list[timedelta]
) -> None:
    clock = FrozenClock(anchor)
    for delay in delays:
        clock.advance(delay)

    today = clock.today()

    assert today == clock.now().astimezone(COMPANY_TZ).date()
    assert today >= anchor


@given(anchor=anchors, seed=seeds, stream=streams, count=st.integers(min_value=1, max_value=200))
def test_ids_are_increasing_uuidv7_with_the_clock_time(
    anchor: date, seed: int, stream: str, count: int
) -> None:
    factory = IdFactory(FrozenClock(anchor), random.Random(f"{seed}:{stream}"), stream)
    reference = FrozenClock(anchor)

    ids = [factory.new() for _ in range(count)]

    assert all(value.version == 7 for value in ids)
    assert all(value.variant == uuid.RFC_4122 for value in ids)
    assert all(earlier < later for earlier, later in pairwise(ids))
    assert [value.int >> 80 for value in ids] == [unix_ms(reference.now()) for _ in range(count)]


@settings(max_examples=25, deadline=None)
@given(anchor=anchors, seed=seeds, count=st.integers(min_value=1, max_value=6000))
def test_ids_keep_increasing_while_the_clock_stands_still(
    anchor: date, seed: int, count: int
) -> None:
    instant = FrozenClock(anchor).now()
    factory = IdFactory(StoppedClock(instant), random.Random(seed), "test")

    ids = [factory.new() for _ in range(count)]

    assert all(earlier < later for earlier, later in pairwise(ids))
    assert ids[0].int >> 80 == unix_ms(instant)
    # Each millisecond holds at least 2048 ids before the next one is borrowed.
    assert ids[-1].int >> 80 <= unix_ms(instant) + count // 2048


@given(anchor=anchors, stream=streams, count=st.integers(min_value=1, max_value=50))
def test_frozen_settings_replay_the_same_ids(anchor: date, stream: str, count: int) -> None:
    settings_ = frozen_settings(anchor)
    first = ids_from_settings(settings_, FrozenClock(anchor), stream)
    second = ids_from_settings(settings_, FrozenClock(anchor), stream)

    assert [first.new() for _ in range(count)] == [second.new() for _ in range(count)]


@given(anchor=anchors, stream=streams, other=streams)
def test_different_streams_give_different_ids(anchor: date, stream: str, other: str) -> None:
    assume(stream != other)
    settings_ = frozen_settings(anchor)

    first = ids_from_settings(settings_, FrozenClock(anchor), stream).new()
    second = ids_from_settings(settings_, FrozenClock(anchor), other).new()

    assert first != second
    assert first.int >> 80 == second.int >> 80
