"""UUIDv7 ids from the application clock."""

import random
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

from testkit import StoppedClock
from verve.core.clock import FrozenClock, unix_ms
from verve.core.config import AppProfile, Settings
from verve.core.ids import DEFAULT_SEED, IdFactory, ids_from_settings

ANCHOR = date(2026, 10, 26)
START = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
COUNTER_MAX = 0xFFF


class ScriptedClock:
    """A clock that returns the given instants in order, then repeats the last one."""

    def __init__(self, *instants: datetime) -> None:
        self._instants: Iterator[datetime] = iter(instants)
        self._last = instants[0]

    def now(self) -> datetime:
        self._last = next(self._instants, self._last)
        return self._last

    def today(self) -> date:
        return self._last.date()


def timestamp_ms(value: uuid.UUID) -> int:
    return value.int >> 80


def counter(value: uuid.UUID) -> int:
    return (value.int >> 64) & COUNTER_MAX


def frozen_settings() -> Settings:
    return Settings(_env_file=None, app_profile=AppProfile.TEST, app_anchor_date=ANCHOR)


def test_ids_are_uuidv7_carrying_the_clock_time() -> None:
    factory = IdFactory(FrozenClock(ANCHOR), random.Random(1), "test")

    first, second = factory.new(), factory.new()

    assert first.version == 7
    assert first.variant == uuid.RFC_4122
    assert timestamp_ms(first) == unix_ms(START)
    assert timestamp_ms(second) == unix_ms(START) + 1


def test_ids_made_in_the_same_millisecond_count_up() -> None:
    factory = IdFactory(StoppedClock(START), random.Random(1), "test")

    first, second, third = factory.new(), factory.new(), factory.new()

    assert timestamp_ms(first) == timestamp_ms(second) == timestamp_ms(third)
    assert counter(second) == counter(first) + 1
    assert counter(third) == counter(first) + 2
    assert first < second < third


def test_a_used_up_counter_borrows_the_next_millisecond() -> None:
    factory = IdFactory(StoppedClock(START), random.Random(1), "test")

    ids = [factory.new() for _ in range(COUNTER_MAX + 2)]

    assert all(earlier < later for earlier, later in pairwise(ids))
    assert timestamp_ms(ids[0]) == unix_ms(START)
    assert timestamp_ms(ids[-1]) == unix_ms(START) + 1


def test_ids_keep_increasing_when_the_clock_steps_back() -> None:
    clock = ScriptedClock(START, START - timedelta(seconds=1), START - timedelta(seconds=2))
    factory = IdFactory(clock, random.Random(1), "test")

    ids = [factory.new() for _ in range(3)]

    assert ids == sorted(ids)
    assert len(set(ids)) == 3
    assert {timestamp_ms(value) for value in ids} == {unix_ms(START)}


def test_without_a_generator_ids_use_system_randomness() -> None:
    factory = IdFactory(FrozenClock(ANCHOR), None, "api")

    assert isinstance(factory._rng, random.SystemRandom)
    assert factory.new().version == 7


def test_a_factory_names_its_stream() -> None:
    factory = IdFactory(FrozenClock(ANCHOR), None, "worker")

    assert factory.stream == "worker"
    assert repr(factory) == "IdFactory(stream='worker')"


def test_frozen_settings_give_reproducible_ids_per_stream() -> None:
    settings = frozen_settings()

    def first_ids(stream: str) -> list[uuid.UUID]:
        factory = ids_from_settings(settings, FrozenClock(ANCHOR), stream)
        return [factory.new() for _ in range(5)]

    assert first_ids("api") == first_ids("api")
    assert first_ids("api") != first_ids("seed")


def test_the_seed_changes_frozen_ids() -> None:
    settings = frozen_settings()
    default = ids_from_settings(settings, FrozenClock(ANCHOR), "api")
    other = ids_from_settings(settings, FrozenClock(ANCHOR), "api", seed=DEFAULT_SEED + 1)

    assert default.new() != other.new()


def test_real_time_settings_give_random_ids() -> None:
    factory = ids_from_settings(Settings(_env_file=None), FrozenClock(ANCHOR), "api")

    assert isinstance(factory._rng, random.SystemRandom)
    assert factory.stream == "api"
