"""The realtime brokers across processes: Redis pub/sub and Postgres LISTEN/NOTIFY.

Two broker objects stand for two processes: the worker that publishes and the API that holds
the open streams.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Final

import psycopg
import pytest
from redis.asyncio import Redis

from testkit.databases import Database
from testkit.jobs import until
from verve.core.broker import (
    POSTGRES_CHANNEL,
    Broker,
    BrokerEvent,
    PostgresBroker,
    RedisBroker,
    redis_channel,
)
from verve.core.db import libpq_url

EVENT: Final = BrokerEvent("notification", uuid.UUID(int=7))

type BrokerPair = tuple[Broker, Broker]


@pytest.fixture
async def redis_pair(redis_url: str) -> AsyncIterator[BrokerPair]:
    api, worker = RedisBroker(redis_url), RedisBroker(redis_url)
    yield api, worker
    await api.aclose()
    await worker.aclose()


@pytest.fixture
async def postgres_pair(database: Database) -> AsyncIterator[BrokerPair]:
    api, worker = PostgresBroker(database.app_url), PostgresBroker(database.app_url)
    yield api, worker
    await api.aclose()
    await worker.aclose()


async def deliver_once(
    pair: BrokerPair, noise: Callable[[uuid.UUID], Awaitable[None]]
) -> list[object]:
    """Open a stream on one broker, send noise and an event from outside, and collect."""
    api, worker = pair
    user = uuid.uuid4()
    stream = api.subscribe(user)
    receiving = asyncio.create_task(anext(stream))
    await until(lambda: api.subscriber_count(user) == 1)
    await noise(user)
    await worker.publish(user, EVENT)
    received = await asyncio.wait_for(receiving, timeout=5)
    await stream.aclose()
    return [received, api.subscriber_count(user)]


async def test_redis_carries_an_event_from_the_worker_to_the_api(
    redis_pair: BrokerPair, redis_url: str
) -> None:
    client = Redis.from_url(redis_url)

    async def noise(user: uuid.UUID) -> None:
        await client.publish(redis_channel(user), "not an event")

    try:
        received = await deliver_once(redis_pair, noise)
    finally:
        await client.aclose()

    assert received == [EVENT, 0]


async def test_postgres_carries_an_event_from_the_worker_to_the_api(
    postgres_pair: BrokerPair, database: Database
) -> None:
    async def noise(_: uuid.UUID) -> None:
        async with await psycopg.AsyncConnection.connect(
            libpq_url(database.app_url), autocommit=True
        ) as conn:
            await conn.execute("SELECT pg_notify(%s, 'not an event')", (POSTGRES_CHANNEL,))

    received = await deliver_once(postgres_pair, noise)

    assert received == [EVENT, 0]
