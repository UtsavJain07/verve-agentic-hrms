"""Optional Redis: a connector with a health ping, fixed-window counters and expiring values.

Redis only speeds things up and shares state between processes. When it is not configured or not
reachable, counters and values fall back to process memory and readiness reports the API as
degraded, not down. Rate limits built on them are then per process.
"""

import asyncio
import math
import time
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Final, Protocol, cast

import structlog
from fastapi import Depends, Request
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

from verve.core.clock import Clock, unix_ms
from verve.core.infra_faults import NO_INFRA_FAULTS, InfraFaults

TIMEOUT_SECONDS: Final = 1.0
KEY_PREFIX: Final = "verve:window"
VALUE_KEY_PREFIX: Final = "verve:value"
# Above this many tracked windows the memory counter drops the ones that have ended.
MEMORY_WINDOWS_SOFT_LIMIT: Final = 10_000
# Above this many stored values the memory store drops the expired ones.
MEMORY_VALUES_SOFT_LIMIT: Final = 10_000
# Where a client goes while Redis is made to be down (`INFRA_FAULTS` `redis:down`): a socket
# path that cannot exist, so every call fails at once as a connection error, with no network.
DOWN_URL: Final = "unix:///dev/null/verve-redis-down"

log = structlog.get_logger(__name__)


class RedisStatus(StrEnum):
    """Health of the Redis connection."""

    OK = "ok"
    ERROR = "error"
    DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class RedisPing:
    """Result of pinging Redis.

    Attributes:
        status: `ok`, `error`, or `disabled` when no URL is configured.
        latency_ms: How long the ping took, or `None` when Redis is disabled.
        detail: A short generic reason when the status is not `ok`.
    """

    status: RedisStatus
    latency_ms: float | None
    detail: str | None


class RedisConnector:
    """Holds the Redis client, if a URL is configured. The client connects lazily.

    Args:
        url: The Redis URL, or `None` when Redis is disabled.
        timeout: Seconds to wait for a connection or a reply.
        faults: Injected faults (dev and test only): with `redis_down`, every call to a
            configured Redis fails as a connection error, so the memory fallbacks engage.
    """

    def __init__(
        self,
        url: str | None,
        *,
        timeout: float = TIMEOUT_SECONDS,
        faults: InfraFaults = NO_INFRA_FAULTS,
    ) -> None:
        self._timeout = timeout
        if faults.redis_down and url is not None:
            url = DOWN_URL
        # No retries: callers fall back to memory at once rather than wait on a dead server.
        self._client = (
            None
            if url is None
            else Redis.from_url(
                url,
                socket_connect_timeout=timeout,
                socket_timeout=timeout,
                retry=Retry(NoBackoff(), 0),
            )
        )

    @property
    def client(self) -> Redis | None:
        """The client, or `None` when Redis is disabled."""
        return self._client

    async def ping(self) -> RedisPing:
        """Ping Redis within the timeout and report its health; never raises."""
        if self._client is None:
            return RedisPing(RedisStatus.DISABLED, None, "not configured")
        started = time.perf_counter()
        try:
            async with asyncio.timeout(self._timeout):
                await self._client.ping()
        except (TimeoutError, RedisTimeoutError):
            return RedisPing(RedisStatus.ERROR, _elapsed_ms(started), "timed out")
        except (RedisError, OSError):
            return RedisPing(RedisStatus.ERROR, _elapsed_ms(started), "unreachable")
        return RedisPing(RedisStatus.OK, _elapsed_ms(started), None)

    async def aclose(self) -> None:
        """Close the client's connections."""
        if self._client is not None:
            await self._client.aclose()


class WindowCounter(Protocol):
    """Counts hits per key in fixed time windows, the building block of rate limits."""

    async def hit(self, key: str, window: timedelta) -> int:
        """Count one hit for `key` and return the hits so far in the current window."""

    async def peek(self, key: str, window: timedelta) -> int:
        """Return the hits for `key` in the current window, without counting one."""

    async def reset(self, key: str, window: timedelta) -> None:
        """Forget the hits for `key` in the current window."""


class MemoryWindowCounter:
    """A window counter in process memory: exact for one process, not shared between processes.

    Args:
        clock: The clock that decides which window a hit falls in.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        # (key, window length in ms) -> (index of the current window, hits in it)
        self._windows: dict[tuple[str, int], tuple[int, int]] = {}

    async def hit(self, key: str, window: timedelta) -> int:
        """Count one hit for `key` and return the hits so far in the current window."""
        window_ms = _window_ms(window)
        now_ms = unix_ms(self._clock.now())
        index = now_ms // window_ms
        slot = (key, window_ms)
        last_index, hits = self._windows.get(slot, (index, 0))
        hits = hits + 1 if last_index == index else 1
        self._windows[slot] = (index, hits)
        if len(self._windows) > MEMORY_WINDOWS_SOFT_LIMIT:
            self._forget_ended_windows(now_ms)
        return hits

    async def peek(self, key: str, window: timedelta) -> int:
        """Return the hits for `key` in the current window, without counting one."""
        window_ms = _window_ms(window)
        index = unix_ms(self._clock.now()) // window_ms
        last_index, hits = self._windows.get((key, window_ms), (index, 0))
        return hits if last_index == index else 0

    async def reset(self, key: str, window: timedelta) -> None:
        """Forget the hits for `key` in the current window."""
        self._windows.pop((key, _window_ms(window)), None)

    def _forget_ended_windows(self, now_ms: int) -> None:
        self._windows = {
            (key, window_ms): (index, hits)
            for (key, window_ms), (index, hits) in self._windows.items()
            if index == now_ms // window_ms
        }


class RedisWindowCounter:
    """A window counter in Redis, shared by every process, that falls back to memory on errors.

    Args:
        client: The Redis client.
        clock: The clock that decides which window a hit falls in.
        timeout: Seconds to wait for Redis before falling back.
    """

    def __init__(self, client: Redis, clock: Clock, *, timeout: float = TIMEOUT_SECONDS) -> None:
        self._client = client
        self._clock = clock
        self._timeout = timeout
        self._fallback = MemoryWindowCounter(clock)
        self._falling_back = False

    async def hit(self, key: str, window: timedelta) -> int:
        """Count one hit for `key` and return the hits so far in the current window."""
        window_ms = _window_ms(window)
        redis_key = self._redis_key(key, window_ms)
        try:
            async with asyncio.timeout(self._timeout), self._client.pipeline() as pipeline:
                pipeline.incr(redis_key)
                # Redis drops the key one window after its first hit; later windows use new keys.
                pipeline.expire(redis_key, math.ceil(window_ms / 1000), nx=True)
                hits, _ = await pipeline.execute()
        except (TimeoutError, RedisError, OSError):
            self._fell_back()
            return await self._fallback.hit(key, window)
        self._recovered()
        return int(hits)

    async def peek(self, key: str, window: timedelta) -> int:
        """Return the hits for `key` in the current window, without counting one."""
        try:
            async with asyncio.timeout(self._timeout):
                hits = await self._client.get(self._redis_key(key, _window_ms(window)))
        except (TimeoutError, RedisError, OSError):
            self._fell_back()
            return await self._fallback.peek(key, window)
        self._recovered()
        return int(hits or 0)

    async def reset(self, key: str, window: timedelta) -> None:
        """Forget the hits for `key` in the current window."""
        await self._fallback.reset(key, window)
        try:
            async with asyncio.timeout(self._timeout):
                await self._client.delete(self._redis_key(key, _window_ms(window)))
        except (TimeoutError, RedisError, OSError):
            self._fell_back()
            return
        self._recovered()

    def _redis_key(self, key: str, window_ms: int) -> str:
        index = unix_ms(self._clock.now()) // window_ms
        return f"{KEY_PREFIX}:{window_ms}:{index}:{key}"

    def _fell_back(self) -> None:
        if not self._falling_back:
            self._falling_back = True
            log.warning("redis_counter_fallback", reason="redis unavailable")

    def _recovered(self) -> None:
        if self._falling_back:
            self._falling_back = False
            log.info("redis_counter_recovered")


class ExpiringStore(Protocol):
    """Short-lived string values, such as "this account is locked until".

    `get` returns `None` once a value's time to live has passed.
    """

    async def get(self, key: str) -> str | None:
        """Return the value stored under `key`, or `None`."""

    async def put(self, key: str, value: str, ttl: timedelta) -> None:
        """Store `value` under `key` for `ttl`."""

    async def delete(self, key: str) -> None:
        """Remove the value stored under `key`, if any."""


class MemoryExpiringStore:
    """Expiring values in process memory, timed by the application clock.

    Args:
        clock: The clock that decides when values expire.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        # key -> (value, expiry in Unix ms)
        self._values: dict[str, tuple[str, int]] = {}

    async def get(self, key: str) -> str | None:
        """Return the value stored under `key`, or `None` once it expired."""
        stored = self._values.get(key)
        if stored is None:
            return None
        value, expires_ms = stored
        if expires_ms <= unix_ms(self._clock.now()):
            del self._values[key]
            return None
        return value

    async def put(self, key: str, value: str, ttl: timedelta) -> None:
        """Store `value` under `key` for `ttl`."""
        now_ms = unix_ms(self._clock.now())
        self._values[key] = (value, now_ms + _window_ms(ttl))
        if len(self._values) > MEMORY_VALUES_SOFT_LIMIT:
            self._values = {k: v for k, v in self._values.items() if v[1] > now_ms}

    async def delete(self, key: str) -> None:
        """Remove the value stored under `key`, if any."""
        self._values.pop(key, None)


class RedisExpiringStore:
    """Expiring values in Redis, shared by every process, that fall back to memory on errors.

    Args:
        client: The Redis client.
        clock: The clock of the memory fallback.
        timeout: Seconds to wait for Redis before falling back.
    """

    def __init__(self, client: Redis, clock: Clock, *, timeout: float = TIMEOUT_SECONDS) -> None:
        self._client = client
        self._timeout = timeout
        self._fallback = MemoryExpiringStore(clock)

    async def get(self, key: str) -> str | None:
        """Return the value stored under `key`, or `None`."""
        try:
            async with asyncio.timeout(self._timeout):
                value = await self._client.get(f"{VALUE_KEY_PREFIX}:{key}")
        except (TimeoutError, RedisError, OSError):
            # Redis is authoritative; the memory copy only answers while it is unreachable.
            return await self._fallback.get(key)
        if value is None:
            return None
        return value.decode() if isinstance(value, bytes) else str(value)

    async def put(self, key: str, value: str, ttl: timedelta) -> None:
        """Store `value` under `key` for `ttl`."""
        # The memory copy keeps the value if Redis goes away before it expires.
        await self._fallback.put(key, value, ttl)
        try:
            async with asyncio.timeout(self._timeout):
                await self._client.set(f"{VALUE_KEY_PREFIX}:{key}", value, px=_window_ms(ttl))
        except (TimeoutError, RedisError, OSError):
            log.warning("redis_store_fallback", reason="redis unavailable")

    async def delete(self, key: str) -> None:
        """Remove the value stored under `key`, if any."""
        await self._fallback.delete(key)
        try:
            async with asyncio.timeout(self._timeout):
                await self._client.delete(f"{VALUE_KEY_PREFIX}:{key}")
        except (TimeoutError, RedisError, OSError):
            log.warning("redis_store_fallback", reason="redis unavailable")


def get_redis(request: Request) -> RedisConnector:
    """FastAPI dependency returning the app's Redis connector."""
    return cast("RedisConnector", request.app.state.redis)


RedisDep = Annotated[RedisConnector, Depends(get_redis)]


def _window_ms(window: timedelta) -> int:
    window_ms = window // timedelta(milliseconds=1)
    if window_ms <= 0:
        raise ValueError("window must be at least one millisecond")
    return window_ms


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)
