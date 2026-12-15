"""Realtime fan-out: tiny events to one user's open streams, in whichever API process holds them.

`publish(user_id, event)` reaches every `subscribe(user_id)` iterator open at that moment. An
event says only what happened and to which record (`notification`, with its id;
`payroll.progress`, with the id of the payroll run whose compute moved on;
`knowledge.progress`, with the id of the document version whose ingestion moved on; or
`agent.run`, with the id of an assistant's run that has new events); whoever
receives it reads the record itself, with its user's own permissions, so nothing private travels
through the broker.

- `RedisBroker`: Redis pub/sub, one channel per user. Used when `REDIS_URL` is set.
- `PostgresBroker`: `NOTIFY verve_user_events` on a direct connection, with the user's id in the
  payload (well under Postgres's 8,000-byte limit). Each process listens on one connection and
  hands events to its own subscribers.
- `MemoryBroker`: within one process, for tests and for a process without a database.

Delivery is best effort: a stream that is closed misses the event, and the client reads the
notification list again when it reconnects. A slow stream's queue drops events rather than grow.
When Redis or the database cannot be reached, `publish` and `subscribe` raise
`BrokerUnavailableError`, so callers handle one error whichever broker is configured.
"""

import asyncio
import contextlib
import json
import uuid
from collections import defaultdict
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Final, Protocol

import psycopg
import structlog
from psycopg.rows import TupleRow
from redis.asyncio import Redis
from redis.exceptions import RedisError

from verve.core.db import libpq_url

POSTGRES_CHANNEL: Final = "verve_user_events"
# Postgres refuses payloads of 8,000 bytes or more; events are far smaller, and anything bigger
# is a bug that must not reach the wire.
MAX_PAYLOAD_BYTES: Final = 7500
QUEUE_SIZE: Final = 100
RECONNECT_SECONDS: Final = 2.0
LISTEN_WAIT_SECONDS: Final = 5.0
REDIS_CONNECT_TIMEOUT_SECONDS: Final = 2.0
# A payroll run's compute moved on; the stream passes it to the browser, which fetches the run.
PAYROLL_PROGRESS_EVENT: Final = "payroll.progress"
# A document version's ingestion moved on a stage; the browser fetches the version.
KNOWLEDGE_PROGRESS_EVENT: Final = "knowledge.progress"
# An assistant's run committed new events; only that run's stream reads them, never the
# notification stream.
AGENT_RUN_EVENT: Final = "agent.run"

log = structlog.get_logger(__name__)


class BrokerUnavailableError(Exception):
    """The broker could not be reached: an event was not sent, or a stream cannot listen.

    Its message names only the kind of failure: a driver's own message may carry the server's
    address.
    """


def _unavailable(broker: str, error: BaseException) -> BrokerUnavailableError:
    return BrokerUnavailableError(f"{broker} is unreachable: {type(error).__name__}.")


@dataclass(frozen=True, slots=True)
class BrokerEvent:
    """Something happened to a record a user can read.

    Attributes:
        type: What happened, such as `notification`.
        id: The record's id.
    """

    type: str
    id: uuid.UUID

    def to_json(self, user_id: uuid.UUID | None = None) -> str:
        """Return the event as JSON, with the recipient when the channel is shared."""
        body = {"type": self.type, "id": str(self.id)}
        if user_id is not None:
            body["user_id"] = str(user_id)
        return json.dumps(body, separators=(",", ":"))


def parse_event(raw: str | bytes) -> tuple[uuid.UUID | None, BrokerEvent] | None:
    """Read an event published by `BrokerEvent.to_json`; `None` if it is not one."""
    try:
        body = json.loads(raw)
        event = BrokerEvent(type=str(body["type"]), id=uuid.UUID(str(body["id"])))
        recipient = body.get("user_id")
        return (None if recipient is None else uuid.UUID(str(recipient))), event
    except (ValueError, KeyError, TypeError):
        return None


class Broker(Protocol):
    """Publishes events to a user's open streams."""

    async def publish(self, user_id: uuid.UUID, event: BrokerEvent) -> None:
        """Send `event` to every stream `user_id` has open.

        Raises:
            BrokerUnavailableError: If the broker cannot be reached.
        """

    def subscribe(self, user_id: uuid.UUID) -> AsyncGenerator[BrokerEvent]:
        """Yield the events published to `user_id` from now on, until the generator is closed.

        Raises:
            BrokerUnavailableError: If the broker cannot be reached or drops the subscription.
        """

    def subscriber_count(self, user_id: uuid.UUID) -> int:
        """Return how many streams of `user_id` this process holds open."""

    async def aclose(self) -> None:
        """Close the broker's connections."""


class MemoryBroker:
    """A broker within one process: each subscriber has a bounded queue."""

    def __init__(self) -> None:
        self._queues: defaultdict[uuid.UUID, set[asyncio.Queue[BrokerEvent]]] = defaultdict(set)

    async def publish(self, user_id: uuid.UUID, event: BrokerEvent) -> None:
        """Put `event` on the queue of each of the user's subscribers."""
        for queue in list(self._queues.get(user_id, ())):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    async def subscribe(self, user_id: uuid.UUID) -> AsyncGenerator[BrokerEvent]:
        """Yield the user's events until the iterator is closed."""
        queue: asyncio.Queue[BrokerEvent] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._queues[user_id].add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            subscribers = self._queues.get(user_id)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    del self._queues[user_id]

    def subscriber_count(self, user_id: uuid.UUID) -> int:
        """Return how many subscribers `user_id` has."""
        return len(self._queues.get(user_id, ()))

    async def aclose(self) -> None:
        """Nothing to close."""


class PostgresBroker:
    """A broker over Postgres `LISTEN`/`NOTIFY`, on a direct (not pooled) connection.

    The listening connection opens with the first subscriber and reconnects if it drops; a
    publisher keeps its own connection, opened on first use.

    Args:
        url: A direct database URL; a pooler in transaction mode would lose the `LISTEN`.
    """

    def __init__(self, url: str) -> None:
        self._url = libpq_url(url)
        self._local = MemoryBroker()
        self._listener: asyncio.Task[None] | None = None
        self._listening = asyncio.Event()
        self._publisher: psycopg.AsyncConnection[TupleRow] | None = None
        self._publish_lock = asyncio.Lock()

    async def publish(self, user_id: uuid.UUID, event: BrokerEvent) -> None:
        """`NOTIFY` the shared channel; every listening process hands it to its subscribers.

        Raises:
            ValueError: If the event is too large for a `NOTIFY` payload.
            BrokerUnavailableError: If the database cannot be reached.
        """
        payload = event.to_json(user_id)
        if len(payload.encode()) > MAX_PAYLOAD_BYTES:
            raise ValueError("A broker event is larger than a NOTIFY payload may be.")
        async with self._publish_lock:
            try:
                # A connection that was lost reads as closed, so the next publish reconnects.
                if self._publisher is None or self._publisher.closed:
                    self._publisher = await psycopg.AsyncConnection.connect(
                        self._url, autocommit=True
                    )
                await self._publisher.execute(
                    "SELECT pg_notify(%s, %s)", (POSTGRES_CHANNEL, payload)
                )
            except (psycopg.Error, OSError) as exc:
                raise _unavailable("The database", exc) from exc

    async def subscribe(self, user_id: uuid.UUID) -> AsyncGenerator[BrokerEvent]:
        """Yield the user's events; the first subscriber starts the listening connection."""
        if self._listener is None or self._listener.done():
            self._listener = asyncio.create_task(self._listen())
        # Wait briefly for LISTEN, so an event published right after subscribing arrives. If the
        # database is down, the stream stays open and receives events once it reconnects.
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(LISTEN_WAIT_SECONDS):
                await self._listening.wait()
        # Closed together with this stream, so the subscriber is gone as soon as it leaves.
        async with contextlib.aclosing(self._local.subscribe(user_id)) as events:
            async for event in events:
                yield event

    def subscriber_count(self, user_id: uuid.UUID) -> int:
        """Return how many subscribers `user_id` has in this process."""
        return self._local.subscriber_count(user_id)

    async def aclose(self) -> None:
        """Stop listening and close both connections."""
        if self._listener is not None:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener
            self._listener = None
        if self._publisher is not None:
            await self._publisher.close()
            self._publisher = None

    async def _listen(self) -> None:
        while True:
            try:
                await self._listen_once()
            except (psycopg.Error, OSError) as exc:
                log.warning("broker_listen_failed", error=type(exc).__name__)
            self._listening.clear()
            await asyncio.sleep(RECONNECT_SECONDS)

    async def _listen_once(self) -> None:
        async with await psycopg.AsyncConnection.connect(self._url, autocommit=True) as conn:
            await conn.execute("LISTEN verve_user_events")
            self._listening.set()
            async for notify in conn.notifies():
                recipient, event = parse_event(notify.payload) or (None, None)
                if recipient is None or event is None:
                    log.warning("broker_event_ignored", channel=notify.channel)
                    continue
                await self._local.publish(recipient, event)


class RedisBroker:
    """A broker over Redis pub/sub: one channel per user, one subscription per stream.

    It keeps its own client: a subscription waits for messages indefinitely, which the
    application's client, with its short socket timeout, would cut off.

    Args:
        url: The Redis URL.
    """

    def __init__(self, url: str) -> None:
        self._client = Redis.from_url(url, socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS)
        self._counts: defaultdict[uuid.UUID, int] = defaultdict(int)

    async def publish(self, user_id: uuid.UUID, event: BrokerEvent) -> None:
        """Publish `event` on the user's channel.

        Raises:
            BrokerUnavailableError: If Redis cannot be reached.
        """
        try:
            await self._client.publish(redis_channel(user_id), event.to_json())
        except (RedisError, OSError) as exc:
            raise _unavailable("Redis", exc) from exc

    async def subscribe(self, user_id: uuid.UUID) -> AsyncGenerator[BrokerEvent]:
        """Yield the events of the user's channel until the iterator is closed.

        Raises:
            BrokerUnavailableError: If Redis cannot be reached or drops the subscription.
        """
        pubsub = self._client.pubsub()
        channel = redis_channel(user_id)
        try:
            try:
                await pubsub.subscribe(channel)
                # The confirmation arrives once Redis has registered the subscription; only then
                # does a publish reach this stream.
                await pubsub.get_message(timeout=REDIS_CONNECT_TIMEOUT_SECONDS)
            except (RedisError, OSError) as exc:
                raise _unavailable("Redis", exc) from exc
            self._counts[user_id] += 1
            try:
                async for message in pubsub.listen():
                    parsed = parse_event(message["data"]) if message["type"] == "message" else None
                    if parsed is not None:
                        yield parsed[1]
            except (RedisError, OSError) as exc:
                raise _unavailable("Redis", exc) from exc
            finally:
                self._counts[user_id] -= 1
                if not self._counts[user_id]:
                    del self._counts[user_id]
        finally:
            with contextlib.suppress(RedisError, OSError):
                await pubsub.aclose()

    def subscriber_count(self, user_id: uuid.UUID) -> int:
        """Return how many subscribers `user_id` has in this process."""
        return self._counts.get(user_id, 0)

    async def aclose(self) -> None:
        """Close the client's connections."""
        await self._client.aclose()


def redis_channel(user_id: uuid.UUID) -> str:
    """Return the Redis channel of a user's events."""
    return f"verve:user:{user_id}"


def broker_for(*, redis_url: str | None, database_url: str | None) -> Broker:
    """Pick the broker: Redis when configured, else Postgres, else memory (one process only).

    Args:
        redis_url: The Redis URL, if any.
        database_url: A direct database URL, if any.

    Returns:
        The broker.
    """
    if redis_url is not None:
        return RedisBroker(redis_url)
    if database_url is not None:
        return PostgresBroker(database_url)
    return MemoryBroker()
