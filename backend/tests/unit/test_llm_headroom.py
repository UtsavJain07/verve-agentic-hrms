"""A specialist's calls go to the fast model with the most room left: tokens this minute, then
requests today. Other calls keep the tier's order.
"""

import math
from dataclasses import replace

from testkit.ai import ManualTicker
from testkit.copilot import model_request
from verve.ai.llm.gateway import Gateway, limits_registry
from verve.ai.llm.quota import Estimate, QuotaScheduler
from verve.ai.llm.registry import load_registry
from verve.ai.llm.types import BudgetClass, PromptRef, Purpose, Tier

SPECIALIST_PROMPT = PromptRef(
    id="copilot.specialist",
    version=1,
    variables={"specialist": "time", "task": "balances", "calendar": "", "tools": ""},
)
FAST = limits_registry(load_registry()).tier_models(Tier.FAST)
DEADLINE = 1e9


def gateway() -> Gateway:
    return Gateway.fake(
        ticker=ManualTicker(),
        limits=True,
        scripts={Purpose.SPECIALIST: "done", Purpose.ANSWER: "Fine [1]."},
    )


def scheduler(of: Gateway) -> QuotaScheduler:
    assert of.quota is not None
    return of.quota


async def test_headroom_is_what_is_left_of_the_minutes_tokens_and_the_days_requests() -> None:
    quota = scheduler(gateway())
    first = FAST[0]
    limits = quota.limits(first)
    assert limits.tpm is not None
    assert limits.rpd is not None

    assert quota.headroom(first) == (limits.tpm, limits.rpd)
    await quota.reserve(
        first, Estimate(tokens=500), budget_class=BudgetClass.INTERACTIVE, deadline=DEADLINE
    )

    assert quota.headroom(first) == (limits.tpm - 500, limits.rpd - 1)


async def test_a_model_without_a_limit_has_unlimited_headroom() -> None:
    quota = scheduler(gateway())
    unlimited = replace(FAST[0], limits=replace(FAST[0].limits, tpm=None))

    assert quota.headroom(unlimited)[0] == math.inf


async def test_a_specialist_goes_to_the_model_with_the_most_tokens_left() -> None:
    fake = gateway()
    quota = scheduler(fake)
    await quota.reserve(
        FAST[0], Estimate(tokens=4_000), budget_class=BudgetClass.INTERACTIVE, deadline=DEADLINE
    )

    reply = await fake.complete(model_request(Purpose.SPECIALIST, SPECIALIST_PROMPT))

    assert reply.model == FAST[1].id


async def test_with_equal_tokens_left_the_model_with_more_requests_left_goes_first() -> None:
    fake = gateway()
    quota = scheduler(fake)
    for model in FAST:
        await quota.reserve(
            model, Estimate(tokens=100), budget_class=BudgetClass.INTERACTIVE, deadline=DEADLINE
        )
    # Two small calls on the first model: the same tokens as one call, one more request.
    for _ in range(2):
        await quota.reserve(
            FAST[0], Estimate(tokens=0), budget_class=BudgetClass.INTERACTIVE, deadline=DEADLINE
        )

    reply = await fake.complete(model_request(Purpose.SPECIALIST, SPECIALIST_PROMPT))

    assert reply.model == FAST[1].id


async def test_other_purposes_keep_the_tiers_order() -> None:
    fake = gateway()
    await scheduler(fake).reserve(
        FAST[0], Estimate(tokens=4_000), budget_class=BudgetClass.INTERACTIVE, deadline=DEADLINE
    )
    prompt = PromptRef(
        id="knowledge.answer", version=1, variables={"question": "Leave?", "sources": "[1] Leave"}
    )

    reply = await fake.complete(model_request(Purpose.ANSWER, prompt, tier=Tier.FAST))

    assert reply.model == FAST[0].id
