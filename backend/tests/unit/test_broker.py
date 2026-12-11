"""The realtime broker: its tiny events, and the broker that works within one process."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any, Final

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from verve.core.broker import (
    MAX_PAYLOAD_BYTES,
    QUEUE_SIZE,
    BrokerEvent,
    BrokerUnavailableError,
    MemoryBroker,
    PostgresBroker,
    RedisBroker,
    broker_for,
    parse_event,
    redis_channel,
)

ME: Final = uuid.UUID(int=1)
SOMEONE_ELSE: Final = uuid.UUID(int=2)
EVENT: Final = BrokerEvent("notification", uuid.UUID(int=3))


def test_an_event_survives_the_round_trip_with_or_without_its_recipient() -> None:
    assert parse_event(EVENT.to_json(ME)) == (ME, EVENT)
    assert parse_event(EVENT.to_json().encode()) == (None, EVENT)
    assert EVENT.to_json() == '{"type":"notification","id":"00000000-0000-0000-0000-000000000003"}'


@pytest.mark.parametrize(
    "raw",
    ["not json", "[]", "{}", '{"type": "notification"}', '{"type": "x", "id": "nope"}'],
)
def test_anything_else_is_not_an_event(raw: str) -> None:
    assert parse_event(raw) is None


def test_a_user_has_a_channel_of_their_own() -> None:
    assert redis_channel(ME) == f"verve:user:{ME}"


async def test_a_subscriber_receives_its_own_users_events_only() -> None:
    broker = MemoryBroker()
    events = broker.subscribe(ME)
    receiving = asyncio.create_task(anext(events))
    await asyncio.sleep(0)

    subscribed = broker.subscriber_count(ME)
    await broker.publish(SOMEONE_ELSE, BrokerEvent("notification", uuid.UUID(int=9)))
    await broker.publish(ME, EVENT)
    received = await receiving
    await events.aclose()

    assert subscribed == 1
    assert received == EVENT
    assert broker.subscriber_count(ME) == 0
    await broker.aclose()


async def test_a_slow_subscriber_loses_events_instead_of_growing_its_queue() -> None:
    broker = MemoryBroker()
    events = broker.subscribe(ME)
    first = asyncio.create_task(anext(events))
    await asyncio.sleep(0)
    await broker.publish(ME, EVENT)
    await first

    for number in range(QUEUE_SIZE + 5):
        await broker.publish(ME, BrokerEvent("notification", uuid.UUID(int=number)))
    kept = [await anext(events) for _ in range(QUEUE_SIZE)]
    await events.aclose()

    assert [event.id.int for event in kept] == list(range(QUEUE_SIZE))


async def test_the_broker_follows_the_configuration() -> None:
    redis = broker_for(redis_url="redis://localhost:6379/0", database_url="postgresql://db/verve")
    postgres = broker_for(redis_url=None, database_url="postgresql://db/verve")
    memory = broker_for(redis_url=None, database_url=None)

    assert isinstance(redis, RedisBroker)
    assert isinstance(postgres, PostgresBroker)
    assert isinstance(memory, MemoryBroker)
    for broker in (redis, postgres, memory):
        await broker.aclose()


async def test_an_event_too_large_for_a_notify_is_refused_before_it_is_sent() -> None:
    broker = PostgresBroker("postgresql://nobody@127.0.0.1:1/verve")
    huge = BrokerEvent("x" * MAX_PAYLOAD_BYTES, uuid.UUID(int=1))

    with pytest.raises(ValueError, match="larger than a NOTIFY payload"):
        await broker.publish(ME, huge)
    await broker.aclose()


async def test_an_unreachable_redis_makes_an_unavailable_broker() -> None:
    # Nothing listens on port 1, so every connection is refused at once.
    broker = RedisBroker("redis://127.0.0.1:1/0")

    with pytest.raises(BrokerUnavailableError, match=r"^Redis is unreachable: ConnectionError\.$"):
        await broker.publish(ME, EVENT)
    with pytest.raises(BrokerUnavailableError, match="Redis is unreachable"):
        await anext(broker.subscribe(ME))
    assert broker.subscriber_count(ME) == 0
    await broker.aclose()


async def test_an_unreachable_database_makes_an_unavailable_broker() -> None:
    broker = PostgresBroker("postgresql://nobody@127.0.0.1:1/verve")

    with pytest.raises(BrokerUnavailableError, match="The database is unreachable"):
        await broker.publish(ME, EVENT)
    await broker.aclose()


class DroppingPubSub:
    """A Redis subscription whose connection drops right after it is confirmed."""

    async def subscribe(self, channel: str) -> None:
        pass

    async def get_message(self, **_: object) -> None:
        pass

    async def listen(self) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "subscribe", "data": 1}
        raise RedisConnectionError("Connection closed by server.")

    async def aclose(self) -> None:
        pass


async def test_a_redis_subscription_that_drops_ends_with_an_unavailable_broker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = RedisBroker("redis://127.0.0.1:1/0")
    monkeypatch.setattr(broker._client, "pubsub", DroppingPubSub)

    with pytest.raises(BrokerUnavailableError, match="Redis is unreachable: ConnectionError"):
        await anext(broker.subscribe(ME))
    assert broker.subscriber_count(ME) == 0
    await broker.aclose()
