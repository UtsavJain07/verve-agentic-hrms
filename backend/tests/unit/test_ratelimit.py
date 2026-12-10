"""Sign-in rate limits and account lockout, on process memory and a frozen clock."""

from datetime import date, timedelta
from typing import Any

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from testkit import LogCapture
from verve.core import redis as redis_module
from verve.core.clock import FrozenClock, unix_ms
from verve.core.errors import RateLimited
from verve.core.ratelimit import (
    ACCOUNT_FAILURE_LIMIT,
    LOGIN_IP_LIMIT,
    PERSONA_IP_LIMIT,
    LoginLimiter,
    lockout_for,
)
from verve.core.redis import (
    MemoryExpiringStore,
    MemoryWindowCounter,
    RedisConnector,
    RedisExpiringStore,
    RedisWindowCounter,
)

EMAIL = "priya.nair@example.com"
IP = "203.0.113.7"
MINUTE = timedelta(minutes=1)


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(date(2026, 10, 26))


@pytest.fixture
def limiter(clock: FrozenClock) -> LoginLimiter:
    return LoginLimiter.for_redis(RedisConnector(None), clock)


async def fail(limiter: LoginLimiter, times: int, email: str = EMAIL) -> None:
    for _ in range(times):
        await limiter.record_failure(email)


async def retry_after(attempt: Any) -> int:
    with pytest.raises(RateLimited) as excinfo:
        await attempt
    return int(excinfo.value.headers["Retry-After"])


@pytest.mark.parametrize(
    ("failures", "minutes"),
    [
        (0, 0),
        (ACCOUNT_FAILURE_LIMIT - 1, 0),
        (ACCOUNT_FAILURE_LIMIT, 1),
        (ACCOUNT_FAILURE_LIMIT + 1, 2),
        (ACCOUNT_FAILURE_LIMIT + 2, 4),
        (ACCOUNT_FAILURE_LIMIT + 5, 32),
        (ACCOUNT_FAILURE_LIMIT + 6, 60),
        (ACCOUNT_FAILURE_LIMIT + 7, 60),
        (10_000, 60),
    ],
)
def test_lockouts_start_at_ten_failures_and_double_up_to_an_hour(
    failures: int, minutes: int
) -> None:
    assert lockout_for(failures) == timedelta(minutes=minutes)


async def test_an_ip_may_try_five_times_a_minute(limiter: LoginLimiter, clock: FrozenClock) -> None:
    for _ in range(LOGIN_IP_LIMIT):
        await limiter.check_ip(IP)

    assert await retry_after(limiter.check_ip(IP)) == 60
    clock.advance(MINUTE)
    await limiter.check_ip(IP)


async def test_retry_after_counts_down_to_the_next_window(
    limiter: LoginLimiter, clock: FrozenClock
) -> None:
    clock.advance(timedelta(seconds=45))
    for _ in range(LOGIN_IP_LIMIT):
        await limiter.check_ip(IP)

    assert await retry_after(limiter.check_ip(IP)) == 15


async def test_each_ip_has_its_own_limit(limiter: LoginLimiter) -> None:
    for _ in range(LOGIN_IP_LIMIT):
        await limiter.check_ip(IP)

    await limiter.check_ip("203.0.113.8")
    await limiter.check_ip(None)
    with pytest.raises(RateLimited):
        await limiter.check_ip(IP)


async def test_requests_without_a_known_ip_share_one_limit(limiter: LoginLimiter) -> None:
    for _ in range(LOGIN_IP_LIMIT):
        await limiter.check_ip(None)

    with pytest.raises(RateLimited):
        await limiter.check_ip(None)


async def test_persona_sign_ins_have_a_separate_larger_limit(limiter: LoginLimiter) -> None:
    for _ in range(PERSONA_IP_LIMIT):
        await limiter.check_persona_ip(IP)

    with pytest.raises(RateLimited, match="Try again in a minute"):
        await limiter.check_persona_ip(IP)
    # Persona sign-ins never use up the password sign-in attempts.
    await limiter.check_ip(IP)


async def test_an_account_locks_at_its_tenth_failure(
    limiter: LoginLimiter, logs: LogCapture
) -> None:
    await fail(limiter, ACCOUNT_FAILURE_LIMIT - 1)
    await limiter.check_account(EMAIL)

    await fail(limiter, 1)

    assert await retry_after(limiter.check_account(EMAIL)) == 60
    (locked,) = logs.events("login_account_locked")
    assert locked["failures"] == ACCOUNT_FAILURE_LIMIT
    assert len(locked["account"]) == 12
    assert EMAIL not in logs.text


async def test_a_lockout_ends_and_the_next_failure_doubles_it(
    limiter: LoginLimiter, clock: FrozenClock
) -> None:
    await fail(limiter, ACCOUNT_FAILURE_LIMIT)
    clock.advance(MINUTE)
    await limiter.check_account(EMAIL)

    await fail(limiter, 1)

    assert await retry_after(limiter.check_account(EMAIL)) == 120


async def test_lockouts_are_capped_at_an_hour(limiter: LoginLimiter) -> None:
    await fail(limiter, ACCOUNT_FAILURE_LIMIT + 10)

    assert await retry_after(limiter.check_account(EMAIL)) == 3600


async def test_failures_are_forgotten_after_the_hour(
    limiter: LoginLimiter, clock: FrozenClock
) -> None:
    await fail(limiter, ACCOUNT_FAILURE_LIMIT - 1)
    clock.advance(timedelta(hours=1))

    await fail(limiter, 1)

    await limiter.check_account(EMAIL)


async def test_a_successful_sign_in_clears_failures_and_lockout(limiter: LoginLimiter) -> None:
    await fail(limiter, ACCOUNT_FAILURE_LIMIT)

    await limiter.record_success(EMAIL)

    await limiter.check_account(EMAIL)
    await fail(limiter, ACCOUNT_FAILURE_LIMIT - 1)
    await limiter.check_account(EMAIL)


async def test_accounts_are_matched_without_case_or_spaces(limiter: LoginLimiter) -> None:
    await fail(limiter, ACCOUNT_FAILURE_LIMIT, email="  Priya.Nair@Example.COM ")

    with pytest.raises(RateLimited, match="for this account"):
        await limiter.check_account(EMAIL)
    await limiter.check_account("arjun.mehta@example.com")


async def test_without_redis_the_limiter_counts_in_memory(limiter: LoginLimiter) -> None:
    assert isinstance(limiter._counter, MemoryWindowCounter)
    assert isinstance(limiter._store, MemoryExpiringStore)


async def test_with_redis_the_limiter_counts_in_redis(clock: FrozenClock) -> None:
    # Nothing listens on port 1; building the limiter never connects.
    connector = RedisConnector("redis://127.0.0.1:1/0")
    try:
        limiter = LoginLimiter.for_redis(connector, clock)

        assert isinstance(limiter._counter, RedisWindowCounter)
        assert isinstance(limiter._store, RedisExpiringStore)
    finally:
        await connector.aclose()


async def test_memory_values_expire_by_the_clock(clock: FrozenClock) -> None:
    store = MemoryExpiringStore(clock)

    await store.put("lock", "until", MINUTE)
    kept = await store.get("lock")
    clock.advance(MINUTE)

    assert kept == "until"
    assert await store.get("lock") is None
    assert await store.get("never-stored") is None


async def test_memory_values_can_be_deleted(clock: FrozenClock) -> None:
    store = MemoryExpiringStore(clock)
    await store.put("lock", "until", MINUTE)

    await store.delete("lock")
    await store.delete("never-stored")

    assert await store.get("lock") is None


async def test_the_memory_store_drops_expired_values_when_it_grows(
    clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(redis_module, "MEMORY_VALUES_SOFT_LIMIT", 2)
    store = MemoryExpiringStore(clock)
    await store.put("old-1", "x", MINUTE)
    await store.put("old-2", "x", MINUTE)
    clock.advance(MINUTE)

    await store.put("new", "y", MINUTE)

    assert list(store._values) == ["new"]


class FlakyValues:
    """Just enough of a Redis client for the value store, whose server can go away."""

    def __init__(self, *, available: bool) -> None:
        self.available = available
        self.values: dict[str, Any] = {}
        self.expiries: dict[str, int] = {}

    def _check(self) -> None:
        if not self.available:
            raise RedisConnectionError("Connection refused")

    async def get(self, key: str) -> Any:
        self._check()
        return self.values.get(key)

    async def set(self, key: str, value: str, *, px: int) -> None:
        self._check()
        self.values[key] = value.encode()
        self.expiries[key] = px

    async def delete(self, key: str) -> None:
        self._check()
        self.values.pop(key, None)


@pytest.fixture
def flaky() -> FlakyValues:
    return FlakyValues(available=True)


async def test_redis_values_live_in_redis_with_a_time_to_live(
    clock: FrozenClock, flaky: FlakyValues
) -> None:
    store = RedisExpiringStore(flaky, clock)

    await store.put("lock", "until", MINUTE)

    assert flaky.values == {"verve:value:lock": b"until"}
    assert flaky.expiries == {"verve:value:lock": 60_000}
    assert await store.get("lock") == "until"
    flaky.values["verve:value:text"] = "plain"
    assert await store.get("text") == "plain"
    await store.delete("lock")
    assert await store.get("lock") is None


async def test_redis_values_fall_back_to_memory_while_redis_is_down(
    clock: FrozenClock, flaky: FlakyValues, logs: LogCapture
) -> None:
    store = RedisExpiringStore(flaky, clock)
    flaky.available = False

    await store.put("lock", "until", MINUTE)
    while_down = await store.get("lock")
    await store.delete("lock")

    assert while_down == "until"
    assert await store.get("lock") is None
    assert len(logs.events("redis_store_fallback")) == 2


async def test_redis_is_authoritative_once_it_answers(
    clock: FrozenClock, flaky: FlakyValues
) -> None:
    store = RedisExpiringStore(flaky, clock)
    await store.put("lock", "until", MINUTE)

    # Someone else cleared the lock in Redis; the memory copy must not resurrect it.
    flaky.values.clear()

    assert await store.get("lock") is None


async def test_resetting_a_counter_while_redis_is_down_resets_the_memory_copy(
    clock: FrozenClock, flaky: FlakyValues, logs: LogCapture
) -> None:
    counter = RedisWindowCounter(flaky, clock)
    flaky.available = False

    await counter.reset("login:fail:account", MINUTE)

    assert len(logs.events("redis_counter_fallback")) == 1


async def test_resetting_a_counter_deletes_its_redis_key(
    clock: FrozenClock, flaky: FlakyValues
) -> None:
    counter = RedisWindowCounter(flaky, clock)
    key = f"verve:window:60000:{unix_ms(clock.now()) // 60_000}:login:fail:account"
    flaky.values[key] = b"3"

    await counter.reset("login:fail:account", MINUTE)

    assert key not in flaky.values


async def test_the_limiter_keeps_locking_while_redis_is_down(
    clock: FrozenClock, flaky: FlakyValues
) -> None:
    flaky.available = False
    limiter = LoginLimiter(MemoryWindowCounter(clock), RedisExpiringStore(flaky, clock), clock)

    await fail(limiter, ACCOUNT_FAILURE_LIMIT)

    with pytest.raises(RateLimited):
        await limiter.check_account(EMAIL)
