"""The AI bulkhead: at most `AI_MAX_CONCURRENT` places, a bounded wait, then 503 `ai-busy`."""

import asyncio
from collections.abc import Iterator

import pytest

from testkit import LogCapture
from verve.core.bulkhead import AiBulkhead, AiKind
from verve.core.config import BulkheadSettings, TracingSettings
from verve.core.errors import AiBusy
from verve.metrics import Metrics, configure_metrics


def bulkhead(places: int = 2, wait: float = 0.2) -> AiBulkhead:
    return AiBulkhead(
        BulkheadSettings(_env_file=None, ai_max_concurrent=places, ai_queue_wait_seconds=wait)
    )


@pytest.fixture
def measured() -> Iterator[Metrics]:
    on = configure_metrics(TracingSettings(_env_file=None, metrics_enabled=True), "verve-api")
    assert on is not None
    yield on
    on.shutdown()


def sample(measured: Metrics, name: str) -> float:
    for line in measured.render().decode().splitlines():
        if line.startswith(name + " "):
            return float(line.rsplit(" ", 1)[1])
    raise AssertionError(name)


async def test_places_up_to_the_limit_are_given_at_once() -> None:
    places = bulkhead(places=2)

    async with places.slot(AiKind.COPILOT), places.slot(AiKind.ANALYTICS):
        assert places.in_use == 2

    assert places.in_use == 0


async def test_a_waiter_gets_the_place_given_back_within_the_wait() -> None:
    places = bulkhead(places=1, wait=1.0)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def hold() -> None:
        async with places.slot(AiKind.COPILOT):
            entered.set()
            await release.wait()

    holder = asyncio.create_task(hold())
    await entered.wait()
    asyncio.get_running_loop().call_later(0.05, release.set)

    async with places.slot(AiKind.POLICY_ANSWER):
        assert places.in_use == 1
    await holder


async def test_past_the_wait_a_request_is_refused_as_busy_and_logged(
    logs: LogCapture, measured: Metrics
) -> None:
    places = bulkhead(places=1, wait=0.1)
    loop = asyncio.get_running_loop()

    async with places.slot(AiKind.COPILOT):
        started = loop.time()
        with pytest.raises(AiBusy) as refused:
            async with places.slot(AiKind.MCP_TOOL):
                pytest.fail("a place was given past the limit")
        waited = loop.time() - started

    assert 0.09 <= waited < 0.5
    assert refused.value.status == 503
    assert refused.value.slug == "ai-busy"
    assert refused.value.headers == {"Retry-After": "5"}
    [rejected] = logs.events("ai_bulkhead_rejected")
    assert (rejected["kind"], rejected["capacity"]) == ("mcp_tool", 1)
    assert sample(measured, "verve_ai_bulkhead_rejected_total") == 1
    assert places.in_use == 0


async def test_the_place_is_given_back_when_the_block_fails(measured: Metrics) -> None:
    places = bulkhead(places=1)
    held: list[float] = []

    async def fail() -> None:
        async with places.slot(AiKind.ANALYTICS):
            held.append(sample(measured, "verve_ai_bulkhead_in_use"))
            raise LookupError

    with pytest.raises(LookupError):
        await fail()

    assert held == [1]
    assert places.in_use == 0
    assert sample(measured, "verve_ai_bulkhead_in_use") == 0
    async with places.slot(AiKind.ANALYTICS):
        pass


async def test_a_cancelled_waiter_takes_no_place() -> None:
    places = bulkhead(places=1, wait=5.0)

    async with places.slot(AiKind.COPILOT):
        waiter = asyncio.create_task(places.slot(AiKind.COPILOT).__aenter__())
        await asyncio.sleep(0.01)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

    assert places.in_use == 0
    async with places.slot(AiKind.COPILOT):
        assert places.in_use == 1


async def test_the_ninth_concurrent_request_waits_then_is_refused() -> None:
    places = bulkhead(places=8, wait=0.2)
    release = asyncio.Event()
    all_held = asyncio.Event()

    async def hold() -> None:
        async with places.slot(AiKind.COPILOT):
            if places.in_use == places.capacity:
                all_held.set()
            await release.wait()

    holders = [asyncio.create_task(hold()) for _ in range(8)]
    await asyncio.wait_for(all_held.wait(), timeout=5)

    with pytest.raises(AiBusy):
        async with places.slot(AiKind.COPILOT):
            pass
    release.set()
    await asyncio.gather(*holders)

    assert places.in_use == 0
