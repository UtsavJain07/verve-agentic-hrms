"""Pinned tiers, the judge's tier and purpose, and the requests left of a model's day.

An evaluation run pins a tier to one model: every call of that tier goes to it alone, with no
failover, and the pin never enters the request's digest, so recordings still match. The judge
tier lists one model; judging is a purpose of its own, which the fake answers only by script.
"""

from collections.abc import Mapping
from dataclasses import replace
from typing import Final

import pytest

from testkit.ai import ManualTicker, prompt, prompts_with
from verve.ai.llm import (
    BudgetClass,
    FakeScriptMissing,
    Gateway,
    LLMRequest,
    PromptRef,
    Purpose,
    QuotaExhausted,
    Tier,
)
from verve.ai.llm.ledger import MemoryUsageSink
from verve.ai.llm.providers import fake_judge
from verve.ai.llm.providers.base import RateLimitHeaders
from verve.ai.llm.registry import load_registry
from verve.ai.llm.types import ModelStatus

STRONG_FIRST: Final = "openai/gpt-oss-120b"
STRONG_SECOND: Final = "qwen/qwen3.8-27b"
JUDGE_MODEL: Final = "qwen/qwen3.8-27b"
PROMPTS: Final = prompts_with(
    prompt("test.pinned", tier="strong", purpose="ground"),
    prompt("eval.probe", tier="judge", purpose="judge"),
)


def gateway(sink: MemoryUsageSink, pins: Mapping[Tier, str] | None = None) -> Gateway:
    """A gateway whose registry models each answer under their own id, with their limits."""
    base = Gateway.fake(
        limits=True,
        ticker=ManualTicker(),
        prompts=PROMPTS,
        sink=sink,
        scripts={Purpose.GROUND: ["grounded"], Purpose.JUDGE: ['{"correct": true}']},
    )
    # The same parts, pinned.
    return Gateway(replace(base._parts, pins=pins))


def strong_request() -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.GROUND,
        tier=Tier.STRONG,
        prompt=PromptRef(id="test.pinned", version=1),
        budget_class=BudgetClass.EVAL,
    )


def judge_request() -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.JUDGE,
        tier=Tier.JUDGE,
        prompt=PromptRef(id="eval.probe", version=1),
        budget_class=BudgetClass.EVAL,
    )


def status_of(gateway: Gateway, model_id: str) -> ModelStatus:
    (found,) = [model for model in gateway.status().models if model.model == model_id]
    return found


def test_the_judge_tier_lists_one_model_and_judging_is_a_purpose() -> None:
    registry = load_registry()

    assert registry.tier_models(Tier.JUDGE) == [registry.models[JUDGE_MODEL]]
    assert Tier.JUDGE in registry.tiers_of(JUDGE_MODEL)
    assert Purpose("judge") is Purpose.JUDGE


async def test_an_unpinned_tier_starts_with_its_first_model() -> None:
    sink = MemoryUsageSink()

    response = await gateway(sink).complete(strong_request())

    assert response.model == STRONG_FIRST


async def test_a_pinned_tier_sends_only_to_its_model_and_keeps_the_digest() -> None:
    plain_sink, pinned_sink = MemoryUsageSink(), MemoryUsageSink()

    plain = await gateway(plain_sink).complete(strong_request())
    pinned = await gateway(pinned_sink, {Tier.STRONG: STRONG_SECOND}).complete(strong_request())

    assert (plain.model, pinned.model) == (STRONG_FIRST, STRONG_SECOND)
    (plain_call,), (pinned_call,) = plain_sink.calls, pinned_sink.calls
    assert pinned_call.model == STRONG_SECOND
    assert pinned_call.request_sha256 == plain_call.request_sha256
    assert pinned_call.prompt_sha256 == plain_call.prompt_sha256


async def test_a_pinned_model_out_of_requests_fails_over_to_nothing() -> None:
    sink = MemoryUsageSink()
    pinned = gateway(sink, {Tier.STRONG: STRONG_FIRST})
    first = load_registry().models[STRONG_FIRST]
    assert pinned.quota is not None
    limit = pinned.quota.limits(first).rpd
    assert limit is not None
    # The provider says the day is spent: the next call has no model to go to.
    await pinned.quota.observe(first, RateLimitHeaders(remaining_requests=0))

    with pytest.raises(QuotaExhausted):
        await pinned.complete(strong_request())

    assert all(call.model != STRONG_SECOND for call in sink.calls)


def test_a_pin_must_name_a_chat_model_of_the_registry() -> None:
    sink = MemoryUsageSink()

    with pytest.raises(ValueError, match="no chat model"):
        gateway(sink, {Tier.JUDGE: "nobody/no-such-model"})
    with pytest.raises(ValueError, match="no chat model"):
        gateway(sink, {Tier.JUDGE: "@cf/baai/bge-small-en-v1.5"})


async def test_the_judge_tier_pinned_to_its_model_answers_a_judge_call() -> None:
    sink = MemoryUsageSink()

    response = await gateway(sink, {Tier.JUDGE: JUDGE_MODEL}).complete(judge_request())

    assert response.model == JUDGE_MODEL
    assert response.text == '{"correct": true}'
    assert [call.purpose for call in sink.calls] == [Purpose.JUDGE]


async def test_the_fake_answers_an_evaluation_prompt_only_from_a_script() -> None:
    unscripted = Gateway.fake(prompts=PROMPTS)
    scripted = Gateway.fake(prompts=PROMPTS, scripts={Purpose.JUDGE: ["graded"]})

    with pytest.raises(FakeScriptMissing):
        await unscripted.complete(judge_request())
    assert (await scripted.complete(judge_request())).text == "graded"
    assert fake_judge.PROMPT_PREFIX == "eval."


async def test_the_requests_left_of_a_models_day_count_down_with_each_call() -> None:
    sink = MemoryUsageSink()
    pinned = gateway(sink, {Tier.STRONG: STRONG_FIRST})
    first = load_registry().models[STRONG_FIRST]
    assert pinned.quota is not None
    limit = pinned.quota.limits(first).rpd
    assert limit is not None

    before = status_of(pinned, STRONG_FIRST).requests_left_today
    await pinned.complete(strong_request())

    assert before == limit
    assert status_of(pinned, STRONG_FIRST).requests_left_today == limit - 1
    assert pinned.quota.requests_left_today(first) == limit - 1


def test_without_quotas_no_model_counts_requests_left_today() -> None:
    fake = Gateway.fake()

    assert {model.requests_left_today for model in fake.status().models} == {None}
