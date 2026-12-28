"""`INFRA_FAULTS`: the grammar, the profiles that may set it, and what each fault acts out."""

import random
import secrets
import time
from datetime import date, timedelta

import pytest
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError

from testkit import LogCapture
from verve.core.clock import FrozenClock
from verve.core.config import (
    INFRA_FAULTS_REFUSED_MESSAGE,
    AppProfile,
    Settings,
    WorkerSettings,
)
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.errors import RateLimited
from verve.core.ids import IdFactory
from verve.core.infra_faults import (
    MAX_DB_LATENCY_MS,
    NO_INFRA_FAULTS,
    InfraFaults,
    announce_infra_faults,
    describe_infra_faults,
    parse_infra_faults,
)
from verve.core.ratelimit import Limit, RateLimiter
from verve.core.redis import RedisConnector, RedisStatus, RedisWindowCounter

# A Redis address that would be reachable if the fault let a call through; nothing connects.
CONFIGURED_REDIS = "redis://127.0.0.1:6379/0"
LATENCY_MS = 200
# Generous room above the injected wait, for a busy machine.
LATENCY_SLACK_SECONDS = 0.5


def _database_url() -> str:
    # A worker needs a database URL; nothing connects to this one.
    return f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("redis:down", InfraFaults(redis_down=True)),
        ("db:latency=200", InfraFaults(db_latency_ms=200)),
        ("db:latency=1", InfraFaults(db_latency_ms=1)),
        ("db:latency=5000", InfraFaults(db_latency_ms=MAX_DB_LATENCY_MS)),
        ("redis:down;db:latency=200", InfraFaults(redis_down=True, db_latency_ms=200)),
        ("db:latency=200;redis:down", InfraFaults(redis_down=True, db_latency_ms=200)),
        ("  redis:down ; db:latency=50  ", InfraFaults(redis_down=True, db_latency_ms=50)),
        (";redis:down;;", InfraFaults(redis_down=True)),
        (" ; ", NO_INFRA_FAULTS),
    ],
)
def test_the_grammar_reads_each_fault_once_in_any_order(text: str, expected: InfraFaults) -> None:
    assert parse_infra_faults(text) == expected


@pytest.mark.parametrize(
    ("text", "position"),
    [
        ("db:latency=0", 1),
        ("db:latency=5001", 1),
        ("db:latency=-5", 1),
        ("db:latency=", 1),
        ("db:latency=2.5", 1),
        ("db:latency=00000200", 1),
        ("redis:up", 1),
        ("REDIS:DOWN", 1),
        ("redis: down", 1),
        ("redis:down;redis:down", 2),
        ("db:latency=100;db:latency=200", 2),
        ("redis:down;db:latency=200;queue:down", 3),
    ],
)
def test_a_bad_item_is_refused_by_its_position_and_never_quoted(text: str, position: int) -> None:
    with pytest.raises(ValueError, match=f"item {position} is not valid") as refused:
        parse_infra_faults(text)

    # The whole message: the grammar and the position, never the item itself.
    assert str(refused.value) == (
        f"INFRA_FAULTS item {position} is not valid: use redis:down or db:latency=<ms> "
        "(1 to 5000), separated by ;, each once."
    )


def test_the_faults_are_described_as_they_would_be_written() -> None:
    assert describe_infra_faults(NO_INFRA_FAULTS) == []
    assert describe_infra_faults(InfraFaults(redis_down=True)) == ["redis:down"]
    both = InfraFaults(redis_down=True, db_latency_ms=LATENCY_MS)

    assert describe_infra_faults(both) == ["redis:down", "db:latency=200"]
    assert parse_infra_faults(";".join(describe_infra_faults(both))) == both


@pytest.mark.parametrize("profile", [AppProfile.DEV, AppProfile.TEST])
@pytest.mark.parametrize("settings_class", [Settings, WorkerSettings])
def test_dev_and_test_processes_read_the_faults(
    settings_class: type[Settings | WorkerSettings], profile: AppProfile, anchor: date
) -> None:
    settings = settings_class(
        _env_file=None,
        app_profile=profile,
        app_anchor_date=anchor,
        database_url=_database_url(),
        infra_faults="redis:down;db:latency=200",  # type: ignore[arg-type]
    )

    assert settings.infra_faults == InfraFaults(redis_down=True, db_latency_ms=LATENCY_MS)


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
@pytest.mark.parametrize("text", ["redis:down", "db:latency=200", "not a fault"])
def test_demo_and_prod_refuse_the_faults_as_written(
    profile: AppProfile, text: str, anchor: date
) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None, app_profile=profile, app_anchor_date=anchor, infra_faults=text)  # type: ignore[arg-type]

    assert INFRA_FAULTS_REFUSED_MESSAGE in str(refused.value)
    assert text not in str(refused.value)


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_demo_and_prod_refuse_faults_given_as_values(profile: AppProfile, anchor: date) -> None:
    with pytest.raises(ValidationError, match="INFRA_FAULTS is for development and tests only"):
        WorkerSettings(
            _env_file=None,
            app_profile=profile,
            app_anchor_date=anchor,
            database_url=_database_url(),
            infra_faults=InfraFaults(redis_down=True),
        )


async def test_redis_down_fails_every_call_as_a_connection_error() -> None:
    redis = RedisConnector(CONFIGURED_REDIS, faults=InfraFaults(redis_down=True))
    client = redis.client
    assert client is not None

    try:
        assert (await redis.ping()).status is RedisStatus.ERROR
        for call in (client.ping(), client.get("verve:probe"), client.incr("verve:probe")):
            started = time.perf_counter()
            with pytest.raises(RedisConnectionError):
                await call
            # Refused at once: no connection is attempted, so nothing waits on a timeout.
            assert time.perf_counter() - started < 1
    finally:
        await redis.aclose()


async def test_with_redis_down_the_limits_count_in_memory() -> None:
    clock = FrozenClock(date(2026, 10, 26))
    redis = RedisConnector(CONFIGURED_REDIS, faults=InfraFaults(redis_down=True))
    assert redis.client is not None
    counter = RedisWindowCounter(redis.client, clock)
    limiter = RateLimiter.for_redis(redis, clock)

    limit = Limit("probe", "caller", 2, timedelta(minutes=1))

    try:
        hits = [await counter.hit("verve:probe", timedelta(minutes=1)) for _ in range(3)]
        await limiter.check(limit)
        await limiter.check(limit)
        with pytest.raises(RateLimited):
            await limiter.check(limit)
    finally:
        await redis.aclose()
    # The memory fallback keeps counting where Redis would have.
    assert hits == [1, 2, 3]


async def test_redis_down_without_a_redis_leaves_it_disabled() -> None:
    redis = RedisConnector(None, faults=InfraFaults(redis_down=True))

    assert redis.client is None
    assert (await redis.ping()).status is RedisStatus.DISABLED


async def _time_an_empty_transaction(latency_ms: int) -> float:
    # An empty transaction never connects, so an unreachable database is enough: what is left
    # is the injected wait.
    engine = make_engine(_database_url())
    clock = FrozenClock(date(2026, 10, 26))
    ids = IdFactory(clock, random.Random(1), "test")
    sessions = make_session_factory(engine, clock=clock, ids=ids, db_latency_ms=latency_ms)
    try:
        started = time.perf_counter()
        for _ in range(2):
            async with transaction(sessions, None):
                pass
        return time.perf_counter() - started
    finally:
        await engine.dispose()


async def test_db_latency_waits_that_long_before_each_transaction() -> None:
    slow = await _time_an_empty_transaction(LATENCY_MS)
    plain = await _time_an_empty_transaction(0)

    # Two transactions, each 200 ms later.
    assert 2 * LATENCY_MS / 1000 <= slow < 2 * LATENCY_MS / 1000 + LATENCY_SLACK_SECONDS
    assert plain < LATENCY_SLACK_SECONDS


def test_a_process_announces_the_faults_it_acts_out(logs: LogCapture) -> None:
    announce_infra_faults(NO_INFRA_FAULTS)
    assert logs.events("infra_fault_active") == []

    announce_infra_faults(InfraFaults(redis_down=True, db_latency_ms=LATENCY_MS))

    [announced] = logs.events("infra_fault_active")
    assert announced["level"] == "warning"
    assert announced["faults"] == ["redis:down", "db:latency=200"]
