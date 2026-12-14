"""A 429 storm and a saturated tier, at the gateway (gates 2a and 2b).

The storm runs in virtual time: 50 calls of about 1.5K tokens over five minutes while the strong
tier's primary answers 429 (retry-after 30 s) for two minutes. Whatever the calls go through, the
reservations the scheduler keeps for the fallback never hold more than its TPM in any 60 s
window. A saturated tier fails at once, in real time: no call waits for a minute that will not
come within its deadline.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Final

import pytest

from testkit.ai import ManualTicker, prompt, prompts_with
from testkit.timing import budget
from verve.ai.llm import (
    BudgetClass,
    CallContext,
    EmbedKind,
    Gateway,
    LLMRequest,
    PromptRef,
    Purpose,
    QuotaExhausted,
    Tier,
)
from verve.ai.llm.faults import Fault, FaultKind
from verve.ai.llm.gateway import limits_registry
from verve.ai.llm.quota import Check, CheckKind, Estimate, MemoryQuotaStore
from verve.ai.llm.registry import load_registry
from verve.ai.llm.types import LLMResponse
from verve.core.clock import SystemTicker

PRIMARY: Final = "openai/gpt-oss-120b"
FALLBACK: Final = "qwen/qwen3.8-27b"
FALLBACK_TPM: Final = 8000
CALLS: Final = 50
SPREAD_SECONDS: Final = 300
STORM_SECONDS: Final = 120
DEADLINE_SECONDS: Final = 30
WINDOW_SECONDS: Final = 60
PROMPTS: Final = prompts_with(
    prompt("test.storm", tier="strong", variables=("sources",), user="Sources:\n{{sources}}"),
)
# About 1,040 tokens of sources and a 390-token answer: some 1.5K tokens a call.
SOURCES: Final = "policy text " * 400
ANSWER: Final = "word " * 300


class LoggingStore(MemoryQuotaStore):
    """A memory store that keeps, per window key, every entry it ever held and when."""

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[str, dict[str, tuple[float, float]]] = {}

    def put_now(self, checks: Sequence[Check], *, member: str, at: float) -> None:
        super().put_now(checks, member=member, at=at)
        for check in checks:
            if check.kind is CheckKind.WINDOW:
                self.entries.setdefault(check.key, {})[member] = (at, check.amount)

    def remove_now(self, checks: Sequence[Check], *, member: str) -> None:
        super().remove_now(checks, member=member)
        for check in checks:
            if check.kind is CheckKind.WINDOW:
                self.entries.get(check.key, {}).pop(member, None)


def ask(deadline: float) -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.ANSWER,
        tier=Tier.STRONG,
        prompt=PromptRef(id="test.storm", version=1, variables={"sources": SOURCES}),
        budget_class=BudgetClass.INTERACTIVE,
        deadline=deadline,
    )


def busiest_minute(entries: Sequence[tuple[float, float]]) -> float:
    """Return the most any 60 s window holds: windows ending at each entry cover them all."""
    return max(
        (sum(amount for at, amount in entries if end - WINDOW_SECONDS < at <= end))
        for end, _ in entries
    )


async def test_a_429_storm_never_passes_the_fallback_s_tpm_in_any_minute() -> None:
    ticker = ManualTicker()
    store = LoggingStore()
    storm = Fault(FaultKind.RATE_LIMITED, target=PRIMARY, window=STORM_SECONDS, retry_after=30)
    gateway = Gateway.fake(
        prompts=PROMPTS,
        ticker=ticker,
        limits=True,
        quota_store=store,
        scripts={Purpose.ANSWER: [ANSWER]},
        faults=[storm],
    )

    async def one(index: int) -> LLMResponse:
        await ticker.sleep(index * SPREAD_SECONDS / CALLS)
        return await gateway.complete(ask(ticker.monotonic() + DEADLINE_SECONDS))

    results = await asyncio.gather(*(one(index) for index in range(CALLS)), return_exceptions=True)

    answered = [result for result in results if isinstance(result, LLMResponse)]
    errors = [result for result in results if not isinstance(result, LLMResponse)]
    assert all(isinstance(error, QuotaExhausted) for error in errors)
    assert len(answered) >= CALLS // 2
    served_by = {response.model for response in answered}
    assert served_by == {PRIMARY, FALLBACK}
    assert any(response.failover_from == PRIMARY for response in answered)
    tokens = list(store.entries[f"verve:quota:{FALLBACK}:tpm:60s"].values())
    assert 0 < busiest_minute(tokens) <= FALLBACK_TPM
    requests = list(store.entries[f"verve:quota:{FALLBACK}:rpm:60s"].values())
    assert busiest_minute(requests) <= 30


def fill(gateway: Gateway, store: MemoryQuotaStore, model_id: str, names: set[str]) -> None:
    """Fill the model's named limits to the brim, as if calls had used them just now."""
    quota = gateway.quota
    assert quota is not None
    model = limits_registry(load_registry()).models[model_id]
    checks = quota.checks(model, Estimate(), BudgetClass.INTERACTIVE)
    full = [replace(check, amount=check.limit) for check in checks if check.name in names]
    store.put_now(full, member=f"full-{model_id}", at=quota.now())


@pytest.mark.parametrize(
    "names",
    [
        pytest.param({"rpd", "neurons"}, id="daily"),
        pytest.param({"rpm"}, id="minute"),
    ],
)
async def test_a_saturated_tier_raises_quota_exhausted_within_a_second(
    names: set[str],
) -> None:
    wall = SystemTicker()
    store = MemoryQuotaStore()
    gateway = Gateway.fake(prompts=PROMPTS, ticker=wall, limits=True, quota_store=store)
    for model_id in (PRIMARY, FALLBACK, "fake/hash-384-v1", "fake/lexical-v1"):
        fill(gateway, store, model_id, names)
    call = CallContext(purpose=Purpose.RETRIEVE, budget_class=BudgetClass.INTERACTIVE)
    started = wall.monotonic()

    errors: list[Any] = []
    for attempt in (
        gateway.complete(ask(wall.monotonic() + DEADLINE_SECONDS)),
        gateway.embed(["sick leave"], kind=EmbedKind.QUERY, call=call),
        gateway.rerank("sick leave", ["Sick leave is 12 days."], call=call),
    ):
        with pytest.raises(QuotaExhausted) as exhausted:
            await attempt
        errors.append(exhausted.value)

    assert wall.monotonic() - started <= budget(1.0)
    assert all(error.retry_after > DEADLINE_SECONDS - 3 for error in errors)
