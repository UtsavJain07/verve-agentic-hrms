"""The gateway under failure, in virtual time: retries, failover, breakers, quotas and budgets.

The fake gateway with limits serves the registry's tiers from the fake provider, so faults aimed
at a model act out on it while every quota and breaker applies; Groq's own answers (headers, 404,
401, 400) come through `httpx.MockTransport`.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Final

import httpx
import pytest
from pydantic import SecretStr

from testkit import LogCapture
from testkit.ai import ManualTicker, prompt, prompts_with
from verve.ai.llm import (
    BudgetClass,
    CallContext,
    DeadlineExceeded,
    EmbedKind,
    Gateway,
    LLMRequest,
    ModelOutputError,
    PromptRef,
    ProviderUnavailable,
    Purpose,
    QuotaExhausted,
    Tier,
)
from verve.ai.llm.breaker import Breakers
from verve.ai.llm.faults import Fault, FaultKind, FaultOperation
from verve.ai.llm.gateway import GatewayParts, limits_registry
from verve.ai.llm.ledger import ErrorClass, MemoryUsageSink
from verve.ai.llm.providers.fake_vectors import FakeEmbedder, FakeReranker
from verve.ai.llm.providers.groq import GroqChat
from verve.ai.llm.quota import CheckKind, Estimate, MemoryQuotaStore, QuotaScheduler
from verve.ai.llm.registry import ModelRegistry, load_registry
from verve.ai.llm.types import BreakerState
from verve.core.config import LlmMode

PRIMARY: Final = "openai/gpt-oss-120b"
FALLBACK: Final = "qwen/qwen3.8-27b"
FAST: Final = "openai/gpt-oss-20b"
PROMPTS: Final = prompts_with(
    prompt("test.ask", tier="strong", variables=("question",)),
)
# The manual ticker starts at 04:30 UTC.
TO_MIDNIGHT: Final = 19.5 * 3600


def ask(tier: Tier = Tier.STRONG, **values: Any) -> LLMRequest:
    fields: dict[str, Any] = {
        "tier": tier,
        "budget_class": BudgetClass.INTERACTIVE,
        **values,
    }
    return LLMRequest(
        purpose=Purpose.REWRITE,
        prompt=PromptRef(id="test.ask", version=1, variables={"question": "Sick leave?"}),
        **fields,
    )


def limited(ticker: ManualTicker, **options: Any) -> Gateway:
    return Gateway.fake(prompts=PROMPTS, ticker=ticker, limits=True, **options)


def call(budget_class: BudgetClass = BudgetClass.INTERACTIVE) -> CallContext:
    return CallContext(purpose=Purpose.RETRIEVE, budget_class=budget_class)


# Gate 2c: retries and failover.


async def test_a_429_with_a_short_retry_after_is_retried_on_the_same_model() -> None:
    ticker = ManualTicker()
    fault = Fault(FaultKind.RATE_LIMITED, target=PRIMARY, count=1, retry_after=5)

    response = await limited(ticker, faults=[fault]).complete(ask())

    assert (response.model, response.retries, response.failover_from) == (PRIMARY, 1, None)
    assert response.latency_ms == 5000


async def test_a_429_with_a_long_retry_after_fails_over_and_cools_the_model_down() -> None:
    ticker = ManualTicker()
    sink = MemoryUsageSink()
    gateway = limited(
        ticker,
        sink=sink,
        faults=[Fault(FaultKind.RATE_LIMITED, target=PRIMARY, count=1, retry_after=30)],
    )

    first = await gateway.complete(ask())
    second = await gateway.complete(ask())
    ticker.advance(30)
    third = await gateway.complete(ask())

    assert (first.model, first.failover_from, first.retries) == (FALLBACK, PRIMARY, 0)
    # While it cools down, the primary is passed over without being called.
    assert (second.model, second.failover_from) == (FALLBACK, PRIMARY)
    assert (third.model, third.failover_from) == (PRIMARY, None)
    assert ticker.monotonic() == 30


async def test_a_cooling_model_is_passed_over_at_once_even_with_a_long_deadline() -> None:
    # A run's deadline (90 s) leaves room to wait out a 30 s cool-down: a person is answered by the
    # next model instead, as the call that met the 429 was.
    ticker = ManualTicker()
    gateway = limited(
        ticker, faults=[Fault(FaultKind.RATE_LIMITED, target=PRIMARY, count=1, retry_after=30)]
    )

    first = await gateway.complete(ask(deadline=90.0))
    second = await gateway.complete(ask(deadline=90.0))

    assert (first.model, second.model) == (FALLBACK, FALLBACK)
    assert second.failover_from == PRIMARY
    assert ticker.monotonic() == 0


async def test_server_errors_back_off_with_jitter_at_most_twice_then_fail_over() -> None:
    ticker = ManualTicker()
    gateway = limited(ticker, faults=[Fault(FaultKind.SERVER_ERROR, target=PRIMARY)])

    response = await gateway.complete(ask())

    assert (response.model, response.retries, response.failover_from) == (FALLBACK, 2, PRIMARY)
    # Full jitter: the waits are at most 0.5 s and 1 s.
    assert 0 < ticker.monotonic() <= 1.5


async def test_a_timeout_is_retried_after_the_attempt_s_whole_time() -> None:
    ticker = ManualTicker()
    gateway = limited(ticker, faults=[Fault(FaultKind.TIMEOUT, target=PRIMARY, count=1)])

    response = await gateway.complete(ask(deadline=100.0))

    assert (response.model, response.retries) == (PRIMARY, 1)
    assert 30 <= ticker.monotonic() <= 30.5


async def test_a_call_past_its_deadline_raises_deadline_exceeded() -> None:
    ticker = ManualTicker()
    sink = MemoryUsageSink()
    gateway = limited(ticker, sink=sink, faults=[Fault(FaultKind.TIMEOUT)])

    with pytest.raises(DeadlineExceeded):
        await gateway.complete(ask(deadline=20.0))

    assert ticker.monotonic() == 20
    (row,) = sink.calls
    assert (row.model, row.error_class) == (PRIMARY, ErrorClass.DEADLINE)


async def test_an_unreachable_provider_is_retried_like_a_server_error() -> None:
    ticker = ManualTicker()
    gateway = limited(ticker, faults=[Fault(FaultKind.UNAVAILABLE, target=PRIMARY, count=2)])

    response = await gateway.complete(ask())

    assert (response.model, response.retries) == (PRIMARY, 2)


async def test_a_pinned_model_never_fails_over() -> None:
    ticker = ManualTicker()
    fault = Fault(FaultKind.RATE_LIMITED, target=PRIMARY, count=1, retry_after=30)

    with pytest.raises(QuotaExhausted) as exhausted:
        await limited(ticker, faults=[fault]).complete(ask(tier=None, model=PRIMARY))

    assert exhausted.value.retry_after == 30


async def test_a_tier_whose_models_all_fail_is_unavailable_with_the_last_failure() -> None:
    ticker = ManualTicker()
    sink = MemoryUsageSink()
    gateway = limited(ticker, sink=sink, faults=[Fault(FaultKind.SERVER_ERROR)])

    with pytest.raises(ProviderUnavailable, match="kept failing"):
        await gateway.complete(ask())

    (row,) = sink.calls
    assert (row.model, row.failover_from, row.retries) == (FALLBACK, PRIMARY, 4)
    assert row.error_class is ErrorClass.SERVER_ERROR


# Gate 2d: breakers.


async def test_a_breaker_opens_after_five_failures_and_a_probe_closes_it() -> None:
    ticker = ManualTicker()
    gateway = limited(ticker, faults=[Fault(FaultKind.SERVER_ERROR, target=PRIMARY, count=5)])

    # Three failures in the first call, two in the second: the fifth opens the breaker.
    await gateway.complete(ask())
    await gateway.complete(ask())
    opened = breakers_of(gateway)
    skipped = await gateway.complete(ask())
    ticker.advance(30)
    probing = breakers_of(gateway)[PRIMARY]
    probe = await gateway.complete(ask())

    assert opened == {
        PRIMARY: BreakerState.OPEN,
        FALLBACK: BreakerState.CLOSED,
        FAST: BreakerState.CLOSED,
    }
    assert (skipped.model, skipped.failover_from, skipped.retries) == (FALLBACK, PRIMARY, 0)
    assert probing is BreakerState.HALF_OPEN
    assert (probe.model, probe.retries) == (PRIMARY, 0)
    assert breakers_of(gateway)[PRIMARY] is BreakerState.CLOSED


async def test_a_failed_probe_opens_the_breaker_again() -> None:
    ticker = ManualTicker()
    gateway = limited(ticker, faults=[Fault(FaultKind.SERVER_ERROR, target=PRIMARY)])
    await gateway.complete(ask())
    await gateway.complete(ask())
    ticker.advance(30)

    response = await gateway.complete(ask())

    assert (response.model, response.failover_from) == (FALLBACK, PRIMARY)
    assert breakers_of(gateway)[PRIMARY] is BreakerState.OPEN


async def test_one_endpoint_s_breaker_leaves_the_others_alone() -> None:
    ticker = ManualTicker()
    gateway = limited(ticker, faults=[Fault(FaultKind.SERVER_ERROR, target=PRIMARY)])
    await gateway.complete(ask())
    await gateway.complete(ask())

    fast = await gateway.complete(ask(tier=Tier.FAST))
    vectors = await gateway.embed(["sick leave"], kind=EmbedKind.QUERY, call=call())

    assert fast.model == FAST
    assert len(vectors.vectors) == 1
    assert breakers_of(gateway) == {
        FAST: BreakerState.CLOSED,
        PRIMARY: BreakerState.OPEN,
        FALLBACK: BreakerState.CLOSED,
    }


async def test_a_tier_with_every_breaker_open_is_unavailable() -> None:
    ticker = ManualTicker()
    sink = MemoryUsageSink()
    fault = Fault(FaultKind.SERVER_ERROR, operation=FaultOperation.RERANK)
    gateway = limited(ticker, sink=sink, faults=[fault])

    with pytest.raises(ProviderUnavailable, match="kept failing"):
        await gateway.rerank("q", ["a"], call=call())
    # The fifth failure, in the second call, opens the breaker: its retry finds it open.
    with pytest.raises(ProviderUnavailable, match="circuit breaker is open"):
        await gateway.rerank("q", ["a"], call=call())
    with pytest.raises(ProviderUnavailable, match="circuit breaker is open"):
        await gateway.rerank("q", ["a"], call=call())

    assert [row.retries for row in sink.calls] == [2, 2, 0]


def breakers_of(gateway: Gateway) -> dict[str, Any]:
    return {
        model.model: model.breaker
        for model in gateway.status().models
        if model.model in {PRIMARY, FALLBACK, FAST}
    }


# Gate 2f: background and eval calls keep 40% of each daily limit for people.


def spend_today(
    gateway: Gateway, store: MemoryQuotaStore, model_id: str, amounts: Mapping[str, float]
) -> None:
    """Count earlier background calls into the model's daily counters."""
    quota = gateway.quota
    assert quota is not None
    model = limits_registry(load_registry()).models[model_id]
    checks = quota.checks(model, Estimate(), BudgetClass.BACKGROUND)
    earlier = [
        replace(check, amount=amounts[check.name])
        for check in checks
        if check.kind is CheckKind.COUNTER and check.name in amounts
    ]
    store.put_now(earlier, member="earlier", at=quota.now())


@pytest.mark.parametrize(
    "amounts",
    [
        pytest.param({"rpd": 60, "rpd_noninteractive": 60}, id="requests"),
        pytest.param({"tpd": 119_500, "tpd_noninteractive": 119_500}, id="tokens"),
    ],
)
async def test_background_and_eval_calls_stop_at_60_percent_of_the_daily_limits(
    amounts: dict[str, float],
) -> None:
    ticker = ManualTicker()
    store = MemoryQuotaStore()
    gateway = limited(ticker, quota_store=store)
    for model_id in (FAST, FALLBACK):
        spend_today(gateway, store, model_id, amounts)

    for budget_class in (BudgetClass.BACKGROUND, BudgetClass.EVAL):
        with pytest.raises(QuotaExhausted) as exhausted:
            await gateway.complete(ask(tier=Tier.FAST, budget_class=budget_class))
        assert exhausted.value.retry_after == pytest.approx(TO_MIDNIGHT, abs=1)
    interactive = await gateway.complete(ask(tier=Tier.FAST))

    assert interactive.model == FAST


async def test_background_embedding_stops_at_60_percent_of_the_daily_neurons() -> None:
    ticker = ManualTicker()
    store = MemoryQuotaStore()
    gateway = limited(ticker, quota_store=store)
    spend_today(
        gateway,
        store,
        "fake/hash-384-v1",
        {"neurons": 5999.9999, "neurons_noninteractive": 5999.9999},
    )

    with pytest.raises(QuotaExhausted):
        await gateway.embed(["sick leave"], kind=EmbedKind.QUERY, call=call(BudgetClass.BACKGROUND))
    with pytest.raises(QuotaExhausted):
        await gateway.rerank("sick leave", ["a"], call=call(BudgetClass.EVAL))
    result = await gateway.embed(["sick leave"], kind=EmbedKind.QUERY, call=call())

    assert result.neurons > 0
    assert gateway.status().daily_neurons == 10_000


# Gate 2h: Groq's headers, and its refusals.


def completion(model: str, text: str = "An answer.") -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        "model": model,
    }


type Handler = Callable[[httpx.Request], httpx.Response]


def groq_gateway(handler: Handler, ticker: ManualTicker, sink: MemoryUsageSink) -> Gateway:
    registry: ModelRegistry = load_registry()
    chat = GroqChat(
        base_url="https://groq.test/openai/v1",
        api_key=SecretStr("not-a-real-key"),
        transport=httpx.MockTransport(handler),
    )
    return Gateway(
        GatewayParts(
            mode=LlmMode.LIVE,
            registry=registry,
            prompts=PROMPTS,
            chat=chat,
            embedder=FakeEmbedder(),
            reranker=FakeReranker(),
            ticker=ticker,
            sink=sink,
            embed_model=registry.models["fake/hash-384-v1"],
            rerank_model=registry.models["fake/lexical-v1"],
            fake_chat=False,
            quota=QuotaScheduler(registry, MemoryQuotaStore(), ticker),
            breakers=Breakers(registry.breaker, ticker),
        )
    )


def model_of(request: httpx.Request) -> str:
    return str(json.loads(request.content)["model"])


async def test_lower_limits_in_groq_s_headers_lower_the_scheduler_s(logs: LogCapture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {
            "x-ratelimit-limit-requests": "50",
            "x-ratelimit-remaining-requests": "49",
            "x-ratelimit-limit-tokens": "6000",
            "x-ratelimit-remaining-tokens": "5000",
            "x-ratelimit-reset-tokens": "10s",
        }
        return httpx.Response(200, json=completion(model_of(request)), headers=headers)

    gateway = groq_gateway(handler, ManualTicker(autojump=False), MemoryUsageSink())

    response = await gateway.complete(ask())
    status = {model.model: model for model in gateway.status().models}
    await gateway.aclose()

    assert response.model == PRIMARY
    assert status[PRIMARY].limits == {"rpm": 10, "rpd": 50, "tpm": 6000, "tpd": 200_000}
    assert status[FALLBACK].limits["tpm"] == 8000
    # The provider counts 1,000 tokens this process never saw: the window holds them.
    assert status[PRIMARY].tokens_left == 5000
    changes = logs.events("quota_limit_changed")
    assert [(line["limit"], line["old"], line["new"]) for line in changes] == [
        ("rpd", 100, 50),
        ("tpm", 8000, 6000),
    ]


async def test_a_model_that_answers_404_is_disabled_and_its_tier_falls_back() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = model_of(request)
        asked.append(model)
        if model == PRIMARY:
            return httpx.Response(404, json={"error": {"message": "model not found"}})
        return httpx.Response(200, json=completion(model))

    gateway = groq_gateway(handler, ManualTicker(autojump=False), MemoryUsageSink())

    first = await gateway.complete(ask())
    second = await gateway.complete(ask())
    available = {model.model: model.available for model in gateway.status().models}
    await gateway.aclose()

    assert (first.model, first.failover_from) == (FALLBACK, PRIMARY)
    assert second.model == FALLBACK
    assert asked == [PRIMARY, FALLBACK, FALLBACK]
    assert available[PRIMARY] is False
    assert available[FALLBACK] is True


async def test_refused_credentials_park_the_provider() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(model_of(request))
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    ticker = ManualTicker(autojump=False)
    gateway = groq_gateway(handler, ticker, MemoryUsageSink())

    with pytest.raises(ProviderUnavailable, match="credentials were refused"):
        await gateway.complete(ask())
    with pytest.raises(ProviderUnavailable):
        await gateway.complete(ask(tier=Tier.FAST))
    ticker.advance(300)
    with pytest.raises(ProviderUnavailable):
        await gateway.complete(ask(tier=Tier.FAST))
    await gateway.aclose()

    # Parked for five minutes after the first refusal, then tried again.
    assert asked == [PRIMARY, FAST]


async def test_an_invalid_request_is_not_retried() -> None:
    asked: list[str] = []
    sink = MemoryUsageSink()

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(model_of(request))
        return httpx.Response(400, json={"error": {"message": "bad request"}})

    gateway = groq_gateway(handler, ManualTicker(autojump=False), sink)

    with pytest.raises(ModelOutputError, match="HTTP 400"):
        await gateway.complete(ask())
    await gateway.aclose()

    assert asked == [PRIMARY]
    assert sink.calls[0].error_class is ErrorClass.INVALID_OUTPUT


async def test_a_429_from_groq_with_retry_after_cools_the_model_down() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = model_of(request)
        asked.append(model)
        if model == PRIMARY:
            return httpx.Response(429, headers={"retry-after": "45"}, json={})
        return httpx.Response(200, json=completion(model))

    ticker = ManualTicker(autojump=False)
    gateway = groq_gateway(handler, ticker, MemoryUsageSink())

    first = await gateway.complete(ask())
    second = await gateway.complete(ask())
    await gateway.aclose()

    assert (first.model, second.model) == (FALLBACK, FALLBACK)
    assert asked == [PRIMARY, FALLBACK, FALLBACK]
    quota = gateway.quota
    assert quota is not None
    assert quota.cooling_for(load_registry().models[PRIMARY]) == 45
