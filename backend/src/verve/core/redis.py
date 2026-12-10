"""Optional Redis: a connector with a health ping, and fixed-window counters for rate limits.

Redis only speeds things up and shares counters between processes. When it is not configured or
not reachable, counters fall back to process memory and readiness reports the API as degraded,
not down.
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

TIMEOUT_SECONDS: Final = 1.0
KEY_PREFIX: Final = "verve:window"
# Above this many tracked windows the memory counter drops the ones that have ended.
MEMORY_WINDOWS_SOFT_LIMIT: Final = 10_000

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
    """

    def __init__(self, url: str | None, *, timeout: float = TIMEOUT_SECONDS) -> None:
        self._timeout = timeout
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
        index = unix_ms(self._clock.now()) // window_ms
        redis_key = f"{KEY_PREFIX}:{window_ms}:{index}:{key}"
        try:
            async with asyncio.timeout(self._timeout), self._client.pipeline() as pipeline:
                pipeline.incr(redis_key)
                # Redis drops the key one window after its first hit; later windows use new keys.
                pipeline.expire(redis_key, math.ceil(window_ms / 1000), nx=True)
                hits, _ = await pipeline.execute()
        except (TimeoutError, RedisError, OSError):
            if not self._falling_back:
                self._falling_back = True
                log.warning("redis_counter_fallback", reason="redis unavailable")
            return await self._fallback.hit(key, window)
        if self._falling_back:
            self._falling_back = False
            log.info("redis_counter_recovered")
        return int(hits)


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
