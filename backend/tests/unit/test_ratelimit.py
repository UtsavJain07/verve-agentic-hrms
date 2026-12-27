"""Rate limits for any route, sign-in limits and account lockout, on memory and a frozen clock."""

import hashlib
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

import pytest
from fastapi import FastAPI
from redis.exceptions import ConnectionError as RedisConnectionError

from testkit import AppRunner, LogCapture
from verve.core import redis as redis_module
from verve.core.clock import FrozenClock, SystemClock, unix_ms
from verve.core.config import AppProfile
from verve.core.errors import RateLimited
from verve.core.ratelimit import (
    ACCOUNT_FAILURE_LIMIT,
    LOGIN_IP_LIMIT,
    PERSONA_IP_LIMIT,
    Limit,
    LoginLimiter,
    RateLimiter,
    RateLimiterDep,
    limiter_clock,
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
# Three requests from one IP every ten minutes.
IP_LIMIT: Final = Limit("test:ip", IP, 3, timedelta(minutes=10))
# A real date long after the anchor, as on a stack frozen at the anchor date.
REAL_NOW: Final = datetime(2027, 6, 1, 4, 30, tzinfo=UTC)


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


# The clock limits count on


def test_limits_keep_the_apps_clock_in_the_test_profile(clock: FrozenClock) -> None:
    assert limiter_clock(AppProfile.TEST, clock) is clock


@pytest.mark.parametrize("profile", [AppProfile.DEV, AppProfile.DEMO, AppProfile.PROD])
def test_limits_count_real_time_in_every_other_profile(
    clock: FrozenClock, profile: AppProfile
) -> None:
    assert isinstance(limiter_clock(profile, clock), SystemClock)


async def test_on_a_frozen_stack_sign_in_limits_count_real_minutes(
    clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A browser journey signs in again and again over real minutes, while a frozen clock moves a
    # millisecond a reading: counted on it, every sign-in of the journey falls into one minute.
    real = {"now": REAL_NOW}
    monkeypatch.setattr(SystemClock, "now", lambda _self: real["now"])
    on_real_time = LoginLimiter.for_redis(
        RedisConnector(None), limiter_clock(AppProfile.DEV, clock)
    )
    on_frozen_time = LoginLimiter.for_redis(RedisConnector(None), clock)
    for _ in range(PERSONA_IP_LIMIT):
        await on_real_time.check_persona_ip(IP)
        await on_frozen_time.check_persona_ip(IP)

    with pytest.raises(RateLimited):
        await on_real_time.check_persona_ip(IP)
    real["now"] += MINUTE
    await on_real_time.check_persona_ip(IP)
    with pytest.raises(RateLimited):
        await on_frozen_time.check_persona_ip(IP)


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

    def pipeline(self) -> Any:
        # These tests count only while the server is away, so counting falls back to memory.
        self._check()
        raise AssertionError("counting in Redis is not part of these tests")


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


async def test_a_peek_counts_nothing(clock: FrozenClock) -> None:
    counter = MemoryWindowCounter(clock)

    unseen = await counter.peek("rate:test", MINUTE)
    await counter.hit("rate:test", MINUTE)
    await counter.hit("rate:test", MINUTE)
    peeks = [await counter.peek("rate:test", MINUTE) for _ in range(3)]

    assert unseen == 0
    assert peeks == [2, 2, 2]
    assert await counter.hit("rate:test", MINUTE) == 3


async def test_a_peek_sees_only_the_current_window(clock: FrozenClock) -> None:
    counter = MemoryWindowCounter(clock)
    await counter.hit("rate:test", MINUTE)

    clock.advance(MINUTE)

    assert await counter.peek("rate:test", MINUTE) == 0
    assert await counter.peek("rate:test", timedelta(hours=1)) == 0


async def test_a_redis_peek_reads_the_windows_count_and_writes_nothing(
    clock: FrozenClock, flaky: FlakyValues
) -> None:
    counter = RedisWindowCounter(flaky, clock)
    key = f"verve:window:60000:{unix_ms(clock.now()) // 60_000}:rate:test"
    flaky.values[key] = b"4"

    seen = await counter.peek("rate:test", MINUTE)
    unseen = await counter.peek("rate:other", MINUTE)

    assert (seen, unseen) == (4, 0)
    assert flaky.values == {key: b"4"}
    assert flaky.expiries == {}


async def test_a_redis_peek_answers_from_memory_while_redis_is_down(
    clock: FrozenClock, flaky: FlakyValues, logs: LogCapture
) -> None:
    counter = RedisWindowCounter(flaky, clock)
    flaky.available = False

    before = await counter.peek("rate:test", MINUTE)
    await counter.hit("rate:test", MINUTE)
    await counter.hit("rate:test", MINUTE)
    after = await counter.peek("rate:test", MINUTE)

    assert (before, after) == (0, 2)
    assert len(logs.events("redis_counter_fallback")) == 1


async def test_the_limiter_keeps_locking_while_redis_is_down(
    clock: FrozenClock, flaky: FlakyValues
) -> None:
    flaky.available = False
    limiter = LoginLimiter(MemoryWindowCounter(clock), RedisExpiringStore(flaky, clock), clock)

    await fail(limiter, ACCOUNT_FAILURE_LIMIT)

    with pytest.raises(RateLimited):
        await limiter.check_account(EMAIL)


@pytest.fixture
def rate_limiter(clock: FrozenClock) -> RateLimiter:
    return RateLimiter.for_redis(RedisConnector(None), clock)


async def test_a_limit_allows_its_requests_in_each_window(
    rate_limiter: RateLimiter, clock: FrozenClock
) -> None:
    for _ in range(IP_LIMIT.limit):
        await rate_limiter.check(IP_LIMIT)

    assert await retry_after(rate_limiter.check(IP_LIMIT)) == 600
    clock.advance(timedelta(minutes=10))
    await rate_limiter.check(IP_LIMIT)


async def test_retry_after_waits_for_the_longest_window_passed(
    rate_limiter: RateLimiter, clock: FrozenClock
) -> None:
    # 10:00 in Kolkata is 04:30 UTC: the minute's window ends in 60 seconds, the hour's in 1800.
    minute = Limit("test:minute", IP, 1, MINUTE)
    hour = Limit("test:hour", IP, 2, timedelta(hours=1))
    await rate_limiter.check(minute, hour)

    assert await retry_after(rate_limiter.check(minute, hour)) == 60
    assert await retry_after(rate_limiter.check(minute, hour)) == 1800
    clock.advance(MINUTE)
    assert await retry_after(rate_limiter.check(minute, hour)) == 1740


async def test_every_limit_counts_the_requests_another_refuses(rate_limiter: RateLimiter) -> None:
    tight = Limit("test:tight", IP, 1, MINUTE)
    loose = Limit("test:loose", IP, 3, MINUTE)
    await rate_limiter.check(tight, loose)
    for _ in range(2):
        with pytest.raises(RateLimited):
            await rate_limiter.check(tight, loose)

    with pytest.raises(RateLimited):
        await rate_limiter.check(loose)


async def test_limits_count_each_name_and_key_apart(rate_limiter: RateLimiter) -> None:
    await rate_limiter.check(Limit("test:ip", IP, 1, MINUTE))
    await rate_limiter.check(Limit("test:ip", "198.51.100.4", 1, MINUTE))
    await rate_limiter.check(Limit("test:email", IP, 1, MINUTE))

    with pytest.raises(RateLimited):
        await rate_limiter.check(Limit("test:ip", IP, 1, MINUTE))


async def test_a_used_up_limit_is_refused_without_counting_a_request(
    rate_limiter: RateLimiter,
) -> None:
    for _ in range(IP_LIMIT.limit - 1):
        await rate_limiter.check(IP_LIMIT)
    for _ in range(5):
        await rate_limiter.check_used_up(IP_LIMIT)

    # The checks above counted nothing: the limit still has its last request.
    await rate_limiter.check(IP_LIMIT)

    assert await retry_after(rate_limiter.check_used_up(IP_LIMIT)) == 600
    assert await retry_after(rate_limiter.check_used_up(IP_LIMIT)) == 600


async def test_a_used_up_limit_is_free_again_in_the_next_window(
    rate_limiter: RateLimiter, clock: FrozenClock
) -> None:
    for _ in range(IP_LIMIT.limit):
        await rate_limiter.check(IP_LIMIT)
    with pytest.raises(RateLimited):
        await rate_limiter.check_used_up(IP_LIMIT)

    clock.advance(timedelta(minutes=10))

    await rate_limiter.check_used_up(IP_LIMIT)
    await rate_limiter.check_used_up(Limit("test:ip", "198.51.100.4", 1, MINUTE))


class Counted:
    """A window counter that keeps the keys it counts."""

    def __init__(self) -> None:
        self.keys: list[tuple[str, timedelta]] = []

    async def hit(self, key: str, window: timedelta) -> int:
        self.keys.append((key, window))
        return 1

    async def reset(self, key: str, window: timedelta) -> None:
        self.keys.remove((key, window))


async def test_limits_count_a_hash_of_their_key_and_never_the_key(clock: FrozenClock) -> None:
    counted = Counted()

    await RateLimiter(counted, clock).check(Limit("test:email", EMAIL, 2, MINUTE))

    digest = hashlib.sha256(EMAIL.encode()).hexdigest()
    assert counted.keys == [(f"rate:test:email:{digest}", MINUTE)]


async def test_the_rate_limiter_counts_in_redis_when_it_is_configured(clock: FrozenClock) -> None:
    # Nothing listens on port 1; building the limiter never connects.
    connector = RedisConnector("redis://127.0.0.1:1/0")
    try:
        assert isinstance(RateLimiter.for_redis(connector, clock)._counter, RedisWindowCounter)
    finally:
        await connector.aclose()
    without_redis = RateLimiter.for_redis(RedisConnector(None), clock)
    assert isinstance(without_redis._counter, MemoryWindowCounter)


async def test_routes_share_the_apps_rate_limiter(app: FastAPI, run_app: AppRunner) -> None:
    seen: list[RateLimiter] = []
    once = Limit("test:once", IP, 1, MINUTE)

    @app.post("/limited")
    async def limited(limiter: RateLimiterDep) -> None:
        seen.append(limiter)
        await limiter.check(once)

    async with run_app(app) as client:
        first = await client.post("/limited")
        second = await client.post("/limited")
        shared = app.state.rate_limiter

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["type"] == "urn:verve:problem:rate-limited"
    assert int(second.headers["retry-after"]) >= 1
    assert seen == [shared, shared]
