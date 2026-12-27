"""Rate limits: a limiter for any route, and the sign-in limits with account lockout.

`RateLimiter` counts each request against the limits a route names, such as "10 a client IP
every 10 minutes", and refuses it once any of them is passed. Limits are fixed windows: a
window's count starts again when the next one begins.

Two limits protect password sign-in (`LoginLimiter`):

- per client IP: 5 attempts a minute, whatever the outcome;
- per account: after 10 failed attempts within an hour the account locks for 1 minute, and
  each further failure doubles the lockout (1, 2, 4 ... capped at 60 minutes). A successful
  sign-in clears the account's failures.

Persona sign-in (the demo role picker) has no password to guess, so it has only a per-IP limit
and never locks anything. Limits answer 429 `rate-limited` with `Retry-After`.

Counters live in Redis when it is configured (shared by every process) and in memory otherwise.
Keys are hashed, so no email or IP address is stored in Redis.
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Final

import structlog
from fastapi import Depends, Request

from verve.core.clock import Clock, SystemClock, unix_ms
from verve.core.config import AppProfile
from verve.core.errors import RateLimited
from verve.core.redis import (
    ExpiringStore,
    MemoryExpiringStore,
    MemoryWindowCounter,
    RedisConnector,
    RedisExpiringStore,
    RedisWindowCounter,
    WindowCounter,
)

LOGIN_IP_LIMIT: Final = 5
# The role picker switches personas often in a demo; this only stops floods.
PERSONA_IP_LIMIT: Final = 30
IP_WINDOW: Final = timedelta(minutes=1)
ACCOUNT_FAILURE_LIMIT: Final = 10
ACCOUNT_WINDOW: Final = timedelta(hours=1)
FIRST_LOCKOUT: Final = timedelta(minutes=1)
MAX_LOCKOUT: Final = timedelta(minutes=60)
UNKNOWN_IP: Final = "unknown"
RATE_LIMITED_DETAIL: Final = "Too many requests. Try again later."

log = structlog.get_logger(__name__)


def limiter_clock(profile: AppProfile, clock: Clock) -> Clock:
    """Return the clock that rate limits count with.

    Limits guard against bursts in real time, so they read the system clock even when business
    time is frozen at an anchor date: a frozen clock barely moves, so a whole browser run would fall
    into one window and its sign-ins would be refused. The test profile keeps the app's clock, so
    tests of the limits stay deterministic.
    """
    return clock if profile is AppProfile.TEST else SystemClock()


def lockout_for(failures: int) -> timedelta:
    """Return how long an account locks after its `failures`-th failure within the window.

    Args:
        failures: Failed attempts so far in the current window.

    Returns:
        Zero below the limit; then 1 minute, doubling with each further failure, at most 60.
    """
    if failures < ACCOUNT_FAILURE_LIMIT:
        return timedelta(0)
    doublings = failures - ACCOUNT_FAILURE_LIMIT
    # 2**6 minutes is already past the cap, so larger shifts are never computed.
    return min(FIRST_LOCKOUT * (1 << min(doublings, 6)), MAX_LOCKOUT)


@dataclass(frozen=True, slots=True)
class Limit:
    """At most `limit` requests for `key` in each window of length `window`.

    Attributes:
        name: What is limited, such as `careers:ip`; it keeps two limits on the same key apart.
        key: Whose requests count together, such as a client IP, or an email address in lower
            case. Only its hash is stored.
        limit: The most requests one window allows.
        window: The length of a window.
    """

    name: str
    key: str
    limit: int
    window: timedelta


class RateLimiter:
    """Counts requests against limits and refuses those that pass one.

    Args:
        counter: Counts requests in fixed windows.
        clock: The clock windows are counted on, as `limiter_clock` chooses it.
    """

    def __init__(self, counter: WindowCounter, clock: Clock) -> None:
        self._counter = counter
        self._clock = clock

    @classmethod
    def for_redis(cls, redis: RedisConnector, clock: Clock) -> "RateLimiter":
        """Build a limiter on Redis when it is configured, else on process memory."""
        if redis.client is None:
            return cls(MemoryWindowCounter(clock), clock)
        return cls(RedisWindowCounter(redis.client, clock), clock)

    async def check(self, *limits: Limit) -> None:
        """Count one request against each of `limits`.

        Every limit counts the request, even once another is passed, so a client that keeps
        trying stays refused.

        Raises:
            RateLimited: If the request passes any of the limits; `Retry-After` is the wait
                until every window it passed has ended.
        """
        passed = [
            limit
            for limit in limits
            if await self._counter.hit(_limit_key(limit), limit.window) > limit.limit
        ]
        if passed:
            raise RateLimited(
                max(self._wait(limit.window) for limit in passed), RATE_LIMITED_DETAIL
            )

    async def check_used_up(self, limit: Limit) -> None:
        """Refuse when `limit` is used up already in this window, without counting a request.

        Some requests count only when they fail, such as a sign-in with a wrong token. Checking
        this first refuses a client that has used its failures up before any work is done.

        Raises:
            RateLimited: If the window holds `limit.limit` requests already.
        """
        if await self._counter.peek(_limit_key(limit), limit.window) >= limit.limit:
            raise RateLimited(self._wait(limit.window), RATE_LIMITED_DETAIL)

    def _wait(self, window: timedelta) -> int:
        window_ms = window // timedelta(milliseconds=1)
        return _seconds(window_ms - unix_ms(self._clock.now()) % window_ms)


def get_rate_limiter(request: Request) -> RateLimiter:
    """FastAPI dependency returning the app's rate limiter."""
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]


class LoginLimiter:
    """Per-IP sign-in limits and per-account lockout.

    Args:
        counter: Counts attempts and failures in fixed windows.
        store: Holds each locked account's lockout end.
        clock: The clock windows and lockouts are counted on, as `limiter_clock` chooses it.
    """

    def __init__(self, counter: WindowCounter, store: ExpiringStore, clock: Clock) -> None:
        self._counter = counter
        self._store = store
        self._clock = clock

    @classmethod
    def for_redis(cls, redis: RedisConnector, clock: Clock) -> "LoginLimiter":
        """Build a limiter on Redis when it is configured, else on process memory."""
        if redis.client is None:
            return cls(MemoryWindowCounter(clock), MemoryExpiringStore(clock), clock)
        return cls(
            RedisWindowCounter(redis.client, clock), RedisExpiringStore(redis.client, clock), clock
        )

    async def check_ip(self, ip: str | None) -> None:
        """Count a password sign-in attempt from `ip`.

        Raises:
            RateLimited: If the IP made more than 5 attempts this minute.
        """
        await self._check_ip("login", ip, LOGIN_IP_LIMIT)

    async def check_persona_ip(self, ip: str | None) -> None:
        """Count a persona sign-in from `ip`.

        Raises:
            RateLimited: If the IP made more than 30 persona sign-ins this minute.
        """
        await self._check_ip("persona", ip, PERSONA_IP_LIMIT)

    async def check_account(self, email: str) -> None:
        """Refuse attempts on a locked account, without checking the password.

        Raises:
            RateLimited: If the account is locked.
        """
        until = await self._store.get(self._lock_key(email))
        now_ms = unix_ms(self._clock.now())
        if until is not None and int(until) > now_ms:
            raise RateLimited(
                _seconds(int(until) - now_ms),
                "Too many failed sign-ins for this account. Try again later.",
            )

    async def record_failure(self, email: str) -> None:
        """Count a failed attempt on an account, locking it once there are too many."""
        account = _account_key(email)
        failures = await self._counter.hit(f"login:fail:{account}", ACCOUNT_WINDOW)
        lockout = lockout_for(failures)
        if lockout <= timedelta(0):
            return
        until_ms = unix_ms(self._clock.now()) + lockout // timedelta(milliseconds=1)
        await self._store.put(self._lock_key(email), str(until_ms), lockout)
        log.warning("login_account_locked", account=account[:12], failures=failures)

    async def record_success(self, email: str) -> None:
        """Clear an account's failures after a successful sign-in."""
        account = _account_key(email)
        await self._counter.reset(f"login:fail:{account}", ACCOUNT_WINDOW)
        await self._store.delete(self._lock_key(email))

    async def _check_ip(self, kind: str, ip: str | None, limit: int) -> None:
        attempts = await self._counter.hit(f"{kind}:ip:{ip or UNKNOWN_IP}", IP_WINDOW)
        if attempts > limit:
            window_ms = IP_WINDOW // timedelta(milliseconds=1)
            remaining_ms = window_ms - unix_ms(self._clock.now()) % window_ms
            raise RateLimited(
                _seconds(remaining_ms),
                "Too many sign-in attempts from your network. Try again in a minute.",
            )

    @staticmethod
    def _lock_key(email: str) -> str:
        return f"login:lock:{_account_key(email)}"


def _account_key(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


def _limit_key(limit: Limit) -> str:
    return f"rate:{limit.name}:{hashlib.sha256(limit.key.encode()).hexdigest()}"


def _seconds(milliseconds: int) -> int:
    return max(1, math.ceil(milliseconds / 1000))
