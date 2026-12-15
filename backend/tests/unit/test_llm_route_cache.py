"""The routing cache: in live mode an exact repeat of a routing call in the last 10 minutes is
answered from memory, with no call, no ledger row and nothing taken from the run's budget.
"""

import uuid
from typing import Final

from testkit.ai import ManualTicker
from testkit.copilot import Harness, copilot_state, model_request, start_turn
from verve.ai.copilot import prompting
from verve.ai.copilot.models import RunEventType
from verve.ai.copilot.state import Plan, Route, RouteKind
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.gateway import Gateway, GatewayParts
from verve.ai.llm.ledger import MemoryUsageSink
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.providers.fake_chat import FakeChat
from verve.ai.llm.providers.fake_vectors import FakeEmbedder, FakeReranker
from verve.ai.llm.registry import FAKE_EMBED_MODEL, FAKE_RERANK_MODEL, load_registry
from verve.ai.llm.route_cache import ROUTE_CACHE_SECONDS, RouteCache
from verve.ai.llm.types import LLMRequest, LLMResponse, Purpose, Usage
from verve.core.config import LlmMode
from verve.core.security import Principal, Role

PROMPTS: Final = PromptRegistry.load()


def live_gateway(ticker: ManualTicker, sink: MemoryUsageSink) -> Gateway:
    """A live gateway whose chat model is the fake one: no network, the live mode's rules."""
    registry = load_registry()
    return Gateway(
        GatewayParts(
            mode=LlmMode.LIVE,
            registry=registry,
            prompts=PROMPTS,
            chat=FakeChat(),
            embedder=FakeEmbedder(),
            reranker=FakeReranker(),
            ticker=ticker,
            sink=sink,
            embed_model=registry.models[FAKE_EMBED_MODEL.id],
            rerank_model=registry.models[FAKE_RERANK_MODEL.id],
            fake_chat=True,
        )
    )


def routing(message: str, budget: RunBudget | None = None) -> LLMRequest:
    state = copilot_state(message)
    request = model_request(Purpose.ROUTE, prompting.route_prompt(state))
    return request.model_copy(update={"run_budget": budget})


async def test_a_repeated_routing_call_is_answered_from_the_cache() -> None:
    sink = MemoryUsageSink()
    gateway = live_gateway(ManualTicker(), sink)
    budget = RunBudget(max_calls=5, max_tokens=6_000)

    first = await gateway.structured(routing("How many casual leave days do I have left?"), Route)
    again = await gateway.structured(
        routing("How many casual leave days do I have left?", budget), Route
    )

    assert not first.cached
    assert again.cached
    assert again.value == first.value
    assert len(sink.calls) == 1
    assert (budget.calls, budget.tokens) == (0, 0)


async def test_after_ten_minutes_or_for_another_question_the_model_is_called() -> None:
    sink = MemoryUsageSink()
    ticker = ManualTicker()
    gateway = live_gateway(ticker, sink)
    question = "Who is my manager?"

    await gateway.structured(routing(question), Route)
    other = await gateway.structured(routing("What was my net pay for September 2026?"), Route)
    ticker.advance(ROUTE_CACHE_SECONDS)
    later = await gateway.structured(routing(question), Route)

    assert not other.cached
    assert not later.cached
    assert len(sink.calls) == 3


async def test_only_routing_calls_are_cached() -> None:
    sink = MemoryUsageSink()
    gateway = live_gateway(ManualTicker(), sink)
    state = copilot_state("Who is out next week and does that break our on-call policy?")
    routed = await gateway.structured(routing(state.message), Route)
    planning = model_request(Purpose.PLAN, prompting.plan_prompt(state, routed.value))

    for _ in range(2):
        await gateway.structured(planning, Plan)

    assert len(sink.calls) == 3


async def test_outside_live_mode_nothing_is_cached() -> None:
    sink = MemoryUsageSink()
    gateway = Gateway.fake(sink=sink)

    for _ in range(2):
        answer = await gateway.structured(routing("Who is my manager?"), Route)
        assert not answer.cached

    assert len(sink.calls) == 2


async def test_the_route_step_reports_a_cached_answer_instead_of_a_call() -> None:
    gateway = live_gateway(ManualTicker(), MemoryUsageSink())
    principal = Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)

    turns = [await start_turn(None, principal, "hello", gateway=gateway) for _ in range(2)]

    routes = [run_route(turn.run) for turn in turns]
    assert routes == [
        {"calls": ["route"], "cached": False},
        {"calls": [], "cached": True},
    ]
    assert [turn.state.route.route for turn in turns if turn.state.route] == [RouteKind.DIRECT] * 2
    assert turns[1].state.usage.calls == turns[0].state.usage.calls - 1


def run_route(run: Harness) -> dict[str, object]:
    [done] = [data for data in run.of_type(RunEventType.NODE_COMPLETED) if data["node"] == "route"]
    return {"calls": done["calls"], "cached": done["cached"]}


def test_a_full_cache_lets_its_oldest_answer_go() -> None:
    ticker = ManualTicker()
    cache = RouteCache(ticker, enabled=True, size=2)
    answer = LLMResponse(
        text="{}",
        finish_reason="stop",
        usage=Usage(input_tokens=1, output_tokens=1),
        model="fake/extractive-v1",
        provider="fake",
        latency_ms=0,
    )

    for digest in ("a", "b", "c"):
        cache.put(digest, answer)

    assert [cache.get(digest) is not None for digest in ("a", "b", "c")] == [False, True, True]
    assert RouteCache(ticker, enabled=False).get("b") is None
