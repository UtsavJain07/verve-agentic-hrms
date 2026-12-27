"""The shared quota store in Redis: one atomic take, and the same answers as the memory store."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
from redis.asyncio import Redis

from testkit.ai import ManualTicker
from verve.ai.llm.quota import (
    Check,
    CheckKind,
    Estimate,
    MemoryQuotaStore,
    QuotaScheduler,
    QuotaWait,
    RedisQuotaStore,
)
from verve.ai.llm.registry import ModelRegistry, load_registry
from verve.ai.llm.types import BudgetClass


@pytest.fixture
async def client(redis_url: str) -> AsyncIterator[Redis]:
    redis = Redis.from_url(redis_url)
    yield redis
    await redis.aclose()


@pytest.fixture
def prefix() -> str:
    """A key prefix of the test's own, so tests sharing the server never meet."""
    return f"test:{uuid.uuid4().hex}"


def window(prefix: str, limit: float, amount: float) -> Check:
    return Check(CheckKind.WINDOW, "tpm", f"{prefix}:tpm", limit, amount)


def counter(prefix: str, limit: float, amount: float) -> Check:
    return Check(CheckKind.COUNTER, "tpd", f"{prefix}:tpd", limit, amount)


async def test_a_take_answers_as_the_memory_store_does(client: Redis, prefix: str) -> None:
    shared, memory = RedisQuotaStore(client), MemoryQuotaStore()
    steps = [
        ([window(prefix, 100, 40), counter(prefix, 1000, 40)], 0.0),
        ([window(prefix, 100, 40), counter(prefix, 1000, 40)], 10.0),
        ([window(prefix, 100, 40), counter(prefix, 1000, 40)], 20.0),
        ([window(prefix, 100, 40)], 60.5),
        ([window(prefix, 100, 101)], 61.0),
        ([counter(prefix, 1000, 950)], 62.0),
    ]
    now = 1_800_000_000.0

    answers = [
        (
            await shared.take(checks, member=f"m{at}", now=now + at, day_left=3600),
            memory.take_now(checks, member=f"m{at}", now=now + at, day_left=3600),
        )
        for checks, at in steps
    ]

    assert all(first == pytest.approx(second) for first, second in answers)
    assert [first for first, _ in answers] == [
        0.0,
        0.0,
        pytest.approx(40.001),
        0.0,
        float("inf"),
        3600.0,
    ]
    assert await shared.used(counter(prefix, 1000, 0), now=now + 62) == 80
    assert await shared.used(window(prefix, 100, 0), now=now + 62) == 80


async def test_concurrent_takes_never_overbook_a_window(client: Redis, prefix: str) -> None:
    store = RedisQuotaStore(client)

    waits = await asyncio.gather(
        *(
            store.take([window(prefix, 8000, 1000)], member=f"m{n}", now=1000.0, day_left=60)
            for n in range(20)
        )
    )

    assert sorted(waits)[:8] == [0.0] * 8
    assert all(wait > 0 for wait in sorted(waits)[8:])
    assert await store.used(window(prefix, 8000, 0), now=1000.0) == 8000


async def test_put_and_remove_add_and_take_back_a_member_s_amounts(
    client: Redis, prefix: str
) -> None:
    store = RedisQuotaStore(client)
    checks = [window(prefix, 100, 12.5), counter(prefix, 1000, 7)]

    await store.put(checks, member="a", at=50.0)
    await store.put([replace(check, amount=1) for check in checks], member="b", at=51.0)
    added = (await store.used(checks[0], now=52), await store.used(checks[1], now=52))
    await store.remove(checks, member="a")

    assert added == (13.5, 8)
    assert await store.used(checks[0], now=52) == 1
    assert await store.used(checks[1], now=52) == 1
    # A window entry leaves 60 seconds after its time.
    assert await store.used(checks[0], now=111.5) == 0


@pytest.fixture
def registry(prefix: str) -> ModelRegistry:
    """The registry with qwen under a model id of the test's own, which keys its quotas."""
    loaded = load_registry()
    qwen = replace(loaded.models["qwen/qwen3.8-27b"], id=f"{prefix}/qwen")
    return replace(loaded, models={**loaded.models, qwen.id: qwen})


async def test_the_scheduler_waits_and_refuses_on_the_shared_store(
    client: Redis, registry: ModelRegistry, prefix: str
) -> None:
    ticker = ManualTicker()
    first = QuotaScheduler(registry, RedisQuotaStore(client), ticker)
    second = QuotaScheduler(registry, RedisQuotaStore(client), ticker)
    qwen = registry.models[f"{prefix}/qwen"]

    await first.reserve(
        qwen, Estimate(tokens=6000), budget_class=BudgetClass.INTERACTIVE, deadline=30
    )
    with pytest.raises(QuotaWait):
        await second.reserve(
            qwen, Estimate(tokens=6000), budget_class=BudgetClass.INTERACTIVE, deadline=30
        )
    # Each process's minute shows its own calls only.
    seen = (first.minute_left(qwen), second.minute_left(qwen))
    kept = await second.reserve(
        qwen, Estimate(tokens=6000), budget_class=BudgetClass.INTERACTIVE, deadline=100
    )
    await kept.settle(tokens=500)

    assert ticker.monotonic() == pytest.approx(60.001)
    # The free plan allows 10 requests a minute (models.yaml).
    assert seen == ((9, 2000), (10, 8000))
    assert second.minute_left(qwen) == (9, 7500)
    key = f"verve:quota:{prefix}/qwen:tpm:60s"
    assert await client.zcard(key) == 1
