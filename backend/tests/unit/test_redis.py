"""The Redis connector and window counters, without a Redis server."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Any, Self

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from testkit import LogCapture
from verve.core import redis as redis_module
from verve.core.clock import FrozenClock
from verve.core.redis import (
    MemoryWindowCounter,
    RedisConnector,
    RedisStatus,
    RedisWindowCounter,
)

MINUTE = timedelta(minutes=1)


class FlakyRedis:
    """Just enough of a Redis client for the counter: pipelines whose server can go away."""

    def __init__(self, *, available: bool, delay: float = 0.0) -> None:
        self.available = available
        self.delay = delay
        self.counts: Counter[str] = Counter()
        self.expiries: list[tuple[str, int, bool]] = []

    def pipeline(self) -> "FlakyPipeline":
        return FlakyPipeline(self)


class FlakyPipeline:
    def __init__(self, server: FlakyRedis) -> None:
        self._server = server
        self._keys: list[str] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    def incr(self, key: str) -> None:
        self._keys.append(key)

    def expire(self, key: str, seconds: int, *, nx: bool) -> None:
        self._server.expiries.append((key, seconds, nx))

    async def execute(self) -> list[Any]:
        await asyncio.sleep(self._server.delay)
        if not self._server.available:
            raise RedisConnectionError("Connection refused")
        (key,) = self._keys
        self._server.counts[key] += 1
        return [self._server.counts[key], True]


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(date(2026, 10, 26))


@pytest.fixture
async def silent_server() -> AsyncIterator[int]:
    """A local TCP server that accepts connections and never answers."""
    writers: list[asyncio.StreamWriter] = []

    async def accept(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writers.append(writer)

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        for writer in writers:
            writer.close()
            await writer.wait_closed()
        server.close()
        await server.wait_closed()


async def test_without_a_url_redis_is_disabled() -> None:
    connector = RedisConnector(None)

    ping = await connector.ping()
    await connector.aclose()

    assert connector.client is None
    assert (ping.status, ping.latency_ms, ping.detail) == (
        RedisStatus.DISABLED,
        None,
        "not configured",
    )


async def test_an_unreachable_server_is_reported_quickly() -> None:
    connector = RedisConnector("redis://127.0.0.1:1/0", timeout=0.5)
    try:
        ping = await connector.ping()
    finally:
        await connector.aclose()

    assert connector.client is not None
    assert ping.status is RedisStatus.ERROR
    assert ping.detail == "unreachable"
    assert ping.latency_ms is not None


async def test_a_server_that_never_answers_times_out(silent_server: int) -> None:
    connector = RedisConnector(f"redis://127.0.0.1:{silent_server}/0", timeout=0.2)
    try:
        ping = await connector.ping()
    finally:
        await connector.aclose()

    assert ping.status is RedisStatus.ERROR
    assert ping.detail == "timed out"


async def test_memory_counter_counts_hits_per_window(clock: FrozenClock) -> None:
    counter = MemoryWindowCounter(clock)

    hits = [await counter.hit("login:jane", MINUTE) for _ in range(3)]
    clock.advance(MINUTE)
    after_window = await counter.hit("login:jane", MINUTE)

    assert hits == [1, 2, 3]
    assert after_window == 1


async def test_memory_counter_keeps_keys_and_window_lengths_apart(clock: FrozenClock) -> None:
    counter = MemoryWindowCounter(clock)

    await counter.hit("login:jane", MINUTE)

    assert await counter.hit("login:ravi", MINUTE) == 1
    assert await counter.hit("login:jane", timedelta(hours=1)) == 1
    assert await counter.hit("login:jane", MINUTE) == 2


@pytest.mark.parametrize("window", [timedelta(0), timedelta(microseconds=999)])
async def test_windows_must_last_a_millisecond(clock: FrozenClock, window: timedelta) -> None:
    with pytest.raises(ValueError, match="at least one millisecond"):
        await MemoryWindowCounter(clock).hit("key", window)


async def test_memory_counter_forgets_windows_that_ended(
    clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(redis_module, "MEMORY_WINDOWS_SOFT_LIMIT", 2)
    counter = MemoryWindowCounter(clock)
    for key in ("a", "b"):
        await counter.hit(key, MINUTE)
    clock.advance(MINUTE)

    await counter.hit("c", MINUTE)

    assert list(counter._windows) == [("c", 60_000)]


async def test_redis_counter_counts_in_redis_with_an_expiry(clock: FrozenClock) -> None:
    server = FlakyRedis(available=True)
    counter = RedisWindowCounter(server, clock)

    hits = [await counter.hit("login:jane", MINUTE) for _ in range(2)]

    assert hits == [1, 2]
    (key,) = server.counts
    assert key.startswith("verve:window:60000:")
    assert key.endswith(":login:jane")
    assert server.expiries[0] == (key, 60, True)


async def test_redis_counter_falls_back_to_memory_and_recovers(
    clock: FrozenClock, logs: LogCapture
) -> None:
    server = FlakyRedis(available=False)
    counter = RedisWindowCounter(server, clock)

    while_down = [await counter.hit("login:jane", MINUTE) for _ in range(2)]
    server.available = True
    after_recovery = await counter.hit("login:jane", MINUTE)

    assert while_down == [1, 2]
    assert after_recovery == 1
    assert len(logs.events("redis_counter_fallback")) == 1
    assert len(logs.events("redis_counter_recovered")) == 1


async def test_a_slow_redis_counter_falls_back_to_memory(clock: FrozenClock) -> None:
    server = FlakyRedis(available=True, delay=1.0)
    counter = RedisWindowCounter(server, clock, timeout=0.01)

    assert await counter.hit("login:jane", MINUTE) == 1
    assert not server.counts
