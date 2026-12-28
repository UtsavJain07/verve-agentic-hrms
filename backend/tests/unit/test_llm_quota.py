"""The quota scheduler and its memory store, in virtual time."""

import asyncio
import itertools
import math
from typing import Final

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from testkit import LogCapture
from testkit.ai import ManualTicker
from verve.ai.llm.providers.base import RateLimitHeaders
from verve.ai.llm.quota import (
    Check,
    CheckKind,
    Estimate,
    FallbackQuotaStore,
    MemoryQuotaStore,
    QuotaScheduler,
    QuotaWait,
    WallTime,
    chat_estimate,
    neurons_for,
)
from verve.ai.llm.registry import ModelRegistry, load_registry
from verve.ai.llm.types import BudgetClass, Message, MessageRole, ToolSpec

QWEN: Final = "qwen/qwen3.8-27b"
BGE: Final = "@cf/baai/bge-small-en-v1.5"
DAY: Final = "2026-10-26"


@pytest.fixture
def registry() -> ModelRegistry:
    return load_registry()


def scheduler(
    registry: ModelRegistry, ticker: ManualTicker, store: MemoryQuotaStore | None = None
) -> QuotaScheduler:
    return QuotaScheduler(registry, store or MemoryQuotaStore(), ticker)


def window(limit: float, amount: float, key: str = "w") -> Check:
    return Check(CheckKind.WINDOW, "tpm", key, limit, amount)


def counter(limit: float, amount: float, key: str = "c") -> Check:
    return Check(CheckKind.COUNTER, "rpd", key, limit, amount)


# The memory store.


def test_a_window_admits_up_to_its_limit_and_then_says_when_it_will_again() -> None:
    store = MemoryQuotaStore()

    taken = [
        store.take_now([window(100, 40)], member=f"m{at}", now=at, day_left=1e6) for at in (0, 10)
    ]
    wait = store.take_now([window(100, 40)], member="m20", now=20, day_left=1e6)

    assert taken == [0.0, 0.0]
    # The first entry leaves the window 60 s after it was taken.
    assert wait == pytest.approx(40.001)
    assert store.take_now([window(100, 40)], member="m60", now=60.001, day_left=1e6) == 0.0


def test_no_sixty_second_window_ever_holds_more_than_the_limit() -> None:
    store = MemoryQuotaStore()
    times: list[tuple[float, float]] = []
    now = 0.0
    while now < 300:
        amount = 700 + (now * 37) % 900
        wait = store.take_now([window(8000, amount)], member=f"m{now}", now=now, day_left=1e6)
        if wait == 0:
            times.append((now, amount))
            now += 1.5
        else:
            now += wait

    worst = max(sum(a for at, a in times if end - 60 < at <= end) for end, _ in times)
    assert worst <= 8000


def test_a_take_is_all_or_nothing() -> None:
    store = MemoryQuotaStore()
    store.put_now([counter(10, 9)], member="earlier", at=0)

    wait = store.take_now([window(100, 50), counter(10, 2)], member="m", now=0, day_left=500)

    assert wait == 500
    assert store.used_now(window(100, 0), now=0) == 0


def test_an_amount_over_the_limit_never_fits() -> None:
    assert (
        MemoryQuotaStore().take_now([window(100, 101)], member="m", now=0, day_left=1) == math.inf
    )


def test_remove_takes_back_one_member_s_entries_and_counts() -> None:
    store = MemoryQuotaStore()
    store.put_now([window(100, 30), counter(10, 3)], member="a", at=0)
    store.put_now([window(100, 20), counter(10, 2)], member="b", at=1)

    store.remove_now([window(100, 30), counter(10, 3)], member="a")

    assert store.used_now(window(100, 0), now=2) == 20
    assert store.used_now(counter(10, 0), now=2) == 2


# Wall time.


def test_wall_time_starts_at_the_ticker_s_instant_and_moves_with_it() -> None:
    ticker = ManualTicker()
    wall = WallTime(ticker)
    start = wall.now()

    ticker.advance(90)

    assert wall.now() - start == 90
    # 04:31:30 UTC: 19 hours, 28 minutes and 30 seconds to midnight.
    assert wall.day_left() == pytest.approx(19 * 3600 + 28 * 60 + 30)


# The scheduler.


async def test_reserve_sleeps_on_the_ticker_while_the_wait_fits_the_slack(
    registry: ModelRegistry,
) -> None:
    ticker = ManualTicker()
    quota = scheduler(registry, ticker)
    qwen = registry.models[QWEN]

    first = await quota.reserve(
        qwen, Estimate(tokens=6000), budget_class=BudgetClass.INTERACTIVE, deadline=100
    )
    second = await quota.reserve(
        qwen, Estimate(tokens=6000), budget_class=BudgetClass.INTERACTIVE, deadline=100
    )

    assert first.model == second.model == QWEN
    assert ticker.monotonic() == pytest.approx(60.001)


async def test_reserve_raises_quota_wait_when_the_wait_passes_the_slack(
    registry: ModelRegistry,
) -> None:
    ticker = ManualTicker()
    quota = scheduler(registry, ticker)
    qwen = registry.models[QWEN]
    await quota.reserve(
        qwen, Estimate(tokens=6000), budget_class=BudgetClass.INTERACTIVE, deadline=30
    )

    with pytest.raises(QuotaWait) as wait:
        await quota.reserve(
            qwen, Estimate(tokens=6000), budget_class=BudgetClass.INTERACTIVE, deadline=30
        )

    assert (wait.value.model, wait.value.wait) == (QWEN, pytest.approx(60.001))
    assert ticker.monotonic() == 0


async def test_settle_replaces_the_estimate_and_release_gives_it_back(
    registry: ModelRegistry,
) -> None:
    ticker = ManualTicker()
    quota = scheduler(registry, ticker)
    qwen = registry.models[QWEN]
    estimate = Estimate(tokens=5000)

    kept = await quota.reserve(qwen, estimate, budget_class=BudgetClass.INTERACTIVE, deadline=30)
    await kept.settle(tokens=1200)
    dropped = await quota.reserve(qwen, estimate, budget_class=BudgetClass.INTERACTIVE, deadline=30)
    await dropped.release()
    await dropped.settle(tokens=1)

    assert quota.minute_left(qwen) == (9, 8000 - 1200)


async def test_background_calls_use_at_most_60_percent_of_a_daily_limit(
    registry: ModelRegistry,
) -> None:
    ticker = ManualTicker()
    store = MemoryQuotaStore()
    quota = scheduler(registry, ticker, store)
    qwen = registry.models[QWEN]
    shared = Check(CheckKind.COUNTER, "rpd", f"verve:quota:{QWEN}:rpd_noninteractive:{DAY}", 60, 59)
    daily = Check(CheckKind.COUNTER, "rpd", f"verve:quota:{QWEN}:rpd:{DAY}", 100, 59)
    store.put_now([shared, daily], member="earlier", at=quota.now())

    await quota.reserve(qwen, Estimate(tokens=10), budget_class=BudgetClass.EVAL, deadline=30)
    with pytest.raises(QuotaWait) as wait:
        await quota.reserve(
            qwen, Estimate(tokens=10), budget_class=BudgetClass.BACKGROUND, deadline=30
        )
    await quota.reserve(
        qwen, Estimate(tokens=10), budget_class=BudgetClass.INTERACTIVE, deadline=30
    )

    assert wait.value.wait == pytest.approx(quota.day_left())
    assert store.used_now(daily, now=quota.now()) == 61


def test_embedding_checks_count_the_account_s_neurons(registry: ModelRegistry) -> None:
    quota = scheduler(registry, ManualTicker())
    bge = registry.models[BGE]

    checks = quota.checks(bge, Estimate(neurons=2.5), BudgetClass.BACKGROUND)

    assert [(check.name, check.key, check.limit, check.amount) for check in checks] == [
        ("rpm", f"verve:quota:{BGE}:rpm:60s", 3000, 1.0),
        ("neurons", f"verve:quota:workers_ai:neurons:{DAY}", 10_000, 2.5),
        (
            "neurons_noninteractive",
            f"verve:quota:workers_ai:neurons_noninteractive:{DAY}",
            6000,
            2.5,
        ),
    ]


async def test_a_cool_down_is_waited_out_or_refused_like_any_wait(registry: ModelRegistry) -> None:
    ticker = ManualTicker()
    quota = scheduler(registry, ticker)
    qwen = registry.models[QWEN]
    quota.cool_down(qwen, 30)

    with pytest.raises(QuotaWait) as wait:
        await quota.reserve(
            qwen, Estimate(tokens=1), budget_class=BudgetClass.BACKGROUND, deadline=30
        )
    await quota.reserve(qwen, Estimate(tokens=1), budget_class=BudgetClass.BACKGROUND, deadline=40)

    assert wait.value.wait == 30
    assert ticker.monotonic() == 30
    assert quota.cooling_for(qwen) == 0


async def test_a_person_s_call_waits_out_only_a_short_cool_down(registry: ModelRegistry) -> None:
    ticker = ManualTicker()
    quota = scheduler(registry, ticker)
    qwen = registry.models[QWEN]
    quota.cool_down(qwen, 30)

    # Longer than `retry_after_max` (10 s): refused at once, however long the deadline.
    with pytest.raises(QuotaWait) as wait:
        await quota.reserve(
            qwen, Estimate(tokens=1), budget_class=BudgetClass.INTERACTIVE, deadline=90
        )
    assert (wait.value.wait, ticker.monotonic()) == (30, 0)

    ticker.advance(21)
    await quota.reserve(qwen, Estimate(tokens=1), budget_class=BudgetClass.INTERACTIVE, deadline=90)

    # The last 9 seconds fit: waited out, like a short `retry-after` on the call itself.
    assert ticker.monotonic() == 30


async def test_lower_limits_in_headers_replace_the_registry_s_and_are_logged(
    registry: ModelRegistry, logs: LogCapture
) -> None:
    quota = scheduler(registry, ManualTicker())
    qwen = registry.models[QWEN]

    await quota.observe(qwen, RateLimitHeaders(limit_requests=14_400, limit_tokens=6000))
    await quota.observe(qwen, RateLimitHeaders(limit_requests=90))
    await quota.observe(qwen, None)

    assert quota.limits(qwen).as_dict() == {"rpm": 10, "rpd": 90, "tpm": 6000, "tpd": 200_000}
    assert [(line["limit"], line["new"]) for line in logs.events("quota_limit_changed")] == [
        ("tpm", 6000),
        ("rpd", 90),
    ]


async def test_a_remaining_count_below_the_scheduler_s_own_lowers_it(
    registry: ModelRegistry,
) -> None:
    ticker = ManualTicker()
    quota = scheduler(registry, ticker)
    qwen = registry.models[QWEN]

    await quota.observe(
        qwen, RateLimitHeaders(remaining_requests=10, remaining_tokens=3000, reset_tokens=20)
    )
    left_now = quota.minute_left(qwen)
    with pytest.raises(QuotaWait):
        await quota.reserve(
            qwen, Estimate(tokens=4000), budget_class=BudgetClass.INTERACTIVE, deadline=10
        )
    ticker.advance(20.5)
    after_reset = quota.minute_left(qwen)

    assert left_now == (10, 3000)
    assert after_reset == (10, 8000)


async def test_concurrent_reservations_never_overbook_a_window(registry: ModelRegistry) -> None:
    ticker = ManualTicker()
    store = MemoryQuotaStore()
    quota = scheduler(registry, ticker, store)
    qwen = registry.models[QWEN]

    async def one() -> float:
        await quota.reserve(
            qwen, Estimate(tokens=3000), budget_class=BudgetClass.INTERACTIVE, deadline=1000
        )
        return ticker.monotonic()

    times = sorted(await asyncio.gather(*(one() for _ in range(6))))

    # Two fit each minute: 6,000 of 8,000 tokens.
    assert times[:2] == [0, 0]
    assert all(later - earlier >= 0 for earlier, later in itertools.pairwise(times))
    assert times[2] >= 60
    assert times[4] >= 120


# Estimates.


def test_a_chat_estimate_counts_characters_messages_tools_and_the_longest_answer() -> None:
    messages = [
        Message(role=MessageRole.SYSTEM, content="x" * 400),
        Message(role=MessageRole.USER, content="y" * 41),
    ]
    tool = ToolSpec(name="search", description="Find things.", parameters={"type": "object"})

    plain = chat_estimate(messages, [], 1024)
    with_tool = chat_estimate(messages, [tool], 1024)

    assert plain == 100 + 11 + 8 + 1024
    assert with_tool > plain


def test_neurons_are_tokens_at_the_model_s_rate(registry: ModelRegistry) -> None:
    assert neurons_for(registry.models[BGE], 1_000_000) == 1841
    assert neurons_for(registry.models[QWEN], 1_000_000) == 0


# The fallback store.


class DownStore:
    """A shared store that cannot be reached."""

    async def take(self, *_args: object, **_kwargs: object) -> float:
        raise RedisConnectionError

    async def put(self, *_args: object, **_kwargs: object) -> None:
        raise RedisConnectionError

    async def remove(self, *_args: object, **_kwargs: object) -> None:
        raise RedisConnectionError

    async def used(self, *_args: object, **_kwargs: object) -> float:
        raise RedisConnectionError


async def test_a_store_that_cannot_be_reached_falls_back_to_memory(logs: LogCapture) -> None:
    local = MemoryQuotaStore()
    store = FallbackQuotaStore(DownStore(), local)

    taken = await store.take([window(100, 60)], member="a", now=0, day_left=1)
    refused = await store.take([window(100, 60)], member="b", now=1, day_left=1)
    await store.put([counter(10, 1)], member="c", at=1)
    used = await store.used(window(100, 0), now=2)
    await store.remove([window(100, 60)], member="a")

    assert (taken, used) == (0.0, 60)
    assert refused > 0
    assert local.used_now(window(100, 0), now=3) == 0
    assert len(logs.events("quota_store_unavailable")) == 5
