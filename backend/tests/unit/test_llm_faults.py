"""Injected faults: which calls they hit, for how long, and `LLM_FAULTS`."""

import pytest

from testkit.ai import ManualTicker
from verve.ai.llm.faults import Fault, FaultInjector, FaultKind, FaultOperation, parse_faults


def hit(
    injector: FaultInjector,
    operation: FaultOperation = FaultOperation.CHAT,
    *,
    tier: str | None = "strong",
    model: str = "openai/gpt-oss-120b",
    provider: str = "groq",
) -> FaultKind | None:
    fault = injector.next_fault(operation, tier=tier, model=model, provider=provider)
    return None if fault is None else fault.kind


def test_a_fault_hits_its_operation_and_its_target_only() -> None:
    injector = FaultInjector(
        [Fault(FaultKind.SERVER_ERROR, operation=FaultOperation.RERANK, target="workers_ai")],
        ManualTicker(),
    )

    assert hit(injector) is None
    assert hit(injector, FaultOperation.EMBED, tier="embed", provider="workers_ai") is None
    assert hit(injector, FaultOperation.RERANK, tier="rerank", provider="workers_ai") == "500"


@pytest.mark.parametrize("target", ["*", "strong", "openai/gpt-oss-120b", "groq"])
def test_a_target_is_any_call_a_tier_a_model_or_a_provider(target: str) -> None:
    injector = FaultInjector([Fault(FaultKind.TIMEOUT, target=target)], ManualTicker())

    assert hit(injector) is FaultKind.TIMEOUT
    assert hit(injector, tier="fast", model="qwen/qwen3.8-27b", provider="fake") is (
        FaultKind.TIMEOUT if target == "*" else None
    )


def test_a_counted_fault_stops_after_its_hits() -> None:
    injector = FaultInjector([Fault(FaultKind.EMPTY, count=2)], ManualTicker())

    assert [hit(injector) for _ in range(3)] == [FaultKind.EMPTY, FaultKind.EMPTY, None]


def test_a_window_runs_from_the_first_hit() -> None:
    ticker = ManualTicker()
    injector = FaultInjector([Fault(FaultKind.RATE_LIMITED, window=120)], ticker)
    ticker.advance(500)

    first = hit(injector)
    ticker.advance(119)
    inside = hit(injector)
    ticker.advance(1)
    after = hit(injector)

    assert (first, inside, after) == (FaultKind.RATE_LIMITED, FaultKind.RATE_LIMITED, None)


def test_the_first_fault_that_hits_wins_and_no_fault_is_falsy() -> None:
    injector = FaultInjector(
        [Fault(FaultKind.BAD_JSON, count=1), Fault(FaultKind.UNAVAILABLE)], ManualTicker()
    )

    assert [hit(injector) for _ in range(2)] == [FaultKind.BAD_JSON, FaultKind.UNAVAILABLE]
    assert not FaultInjector([], ManualTicker())


def test_llm_faults_reads_operations_targets_kinds_and_counts() -> None:
    faults = parse_faults(
        "rerank:500; embed:timeout ;chat.strong:429:5;chat.qwen/qwen3.8-27b:empty"
    )

    assert faults == (
        Fault(FaultKind.SERVER_ERROR, operation=FaultOperation.RERANK),
        Fault(FaultKind.TIMEOUT, operation=FaultOperation.EMBED),
        Fault(FaultKind.RATE_LIMITED, operation=FaultOperation.CHAT, target="strong", count=5),
        Fault(FaultKind.EMPTY, operation=FaultOperation.CHAT, target="qwen/qwen3.8-27b"),
    )
    assert parse_faults(None) == ()
    assert parse_faults(" ; ") == ()


@pytest.mark.parametrize(
    "text",
    ["chat", "chat:500:1:2", "talk:500", "chat:418", "chat:429:0", "chat:429:x"],
)
def test_llm_faults_refuses_items_that_do_not_follow_the_format(text: str) -> None:
    with pytest.raises(ValueError, match=text.split(":", maxsplit=1)[0]):
        parse_faults(text)
