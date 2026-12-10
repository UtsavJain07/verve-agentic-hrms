"""The Redis connector and the shared window counter against a real Redis."""

import secrets
from collections.abc import AsyncIterator
from datetime import date, timedelta

import pytest
from redis.asyncio import Redis

from verve.core.clock import FrozenClock
from verve.core.redis import RedisConnector, RedisStatus, RedisWindowCounter

MINUTE = timedelta(minutes=1)


@pytest.fixture
async def connector(redis_url: str) -> AsyncIterator[RedisConnector]:
    redis = RedisConnector(redis_url)
    yield redis
    await redis.aclose()


@pytest.fixture
def client(connector: RedisConnector) -> Redis:
    assert connector.client is not None
    return connector.client


async def test_ping(connector: RedisConnector) -> None:
    ping = await connector.ping()

    assert ping.status is RedisStatus.OK
    assert ping.detail is None
    assert ping.latency_ms is not None


async def test_the_counter_counts_per_window_and_expires_its_keys(client: Redis) -> None:
    clock = FrozenClock(date(2026, 10, 26))
    counter = RedisWindowCounter(client, clock)
    key = f"login:{secrets.token_hex(4)}"

    hits = [await counter.hit(key, MINUTE) for _ in range(3)]
    clock.advance(MINUTE)
    next_window = await counter.hit(key, MINUTE)

    assert hits == [1, 2, 3]
    assert next_window == 1
    redis_keys = await client.keys(f"verve:window:60000:*:{key}")
    assert len(redis_keys) == 2
    for redis_key in redis_keys:
        assert 0 < await client.ttl(redis_key) <= 60
