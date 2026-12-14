"""What follows a failed attempt, and the circuit breaker of an endpoint."""

import random
from typing import Final

import pytest

from testkit.ai import ManualTicker
from verve.ai.llm.breaker import Breaker, Breakers
from verve.ai.llm.providers.base import FailureKind, ProviderFailure
from verve.ai.llm.registry import BreakerSettings, RetrySettings
from verve.ai.llm.retry import PROVIDER_PARK_SECONDS, Action, Decision, RetryPolicy
from verve.ai.llm.types import BreakerState

SLACK: Final = 27.0


def policy(seed: int = 0) -> RetryPolicy:
    return RetryPolicy(RetrySettings(), random.Random(seed))


def failure(kind: FailureKind, retry_after: float | None = None) -> ProviderFailure:
    return ProviderFailure(kind, retry_after=retry_after)


# Retries.


@pytest.mark.parametrize("retry_after", [0.5, 10.0])
def test_a_429_within_ten_seconds_and_the_slack_is_retried_after_its_wait(
    retry_after: float,
) -> None:
    decision = policy().decide(
        failure(FailureKind.RATE_LIMITED, retry_after), retries=0, slack=SLACK
    )

    assert decision == Decision(Action.RETRY, retry_after)


@pytest.mark.parametrize(
    ("retry_after", "slack", "retries"),
    [
        pytest.param(10.5, SLACK, 0, id="longer than ten seconds"),
        pytest.param(8.0, 5.0, 0, id="longer than the slack"),
        pytest.param(1.0, SLACK, 2, id="retried twice already"),
    ],
)
def test_any_other_429_cools_the_model_down_for_its_wait(
    retry_after: float, slack: float, retries: int
) -> None:
    decision = policy().decide(
        failure(FailureKind.RATE_LIMITED, retry_after), retries=retries, slack=slack
    )

    assert decision == Decision(Action.COOL_DOWN, retry_after)


def test_a_429_without_retry_after_backs_off_like_a_server_error() -> None:
    decision = policy().decide(failure(FailureKind.RATE_LIMITED), retries=0, slack=SLACK)

    assert decision.action is Action.RETRY
    assert 0 <= decision.wait <= 0.5


@pytest.mark.parametrize(
    "kind",
    [FailureKind.SERVER_ERROR, FailureKind.TIMEOUT, FailureKind.CONNECTION, FailureKind.EMPTY],
)
def test_transient_failures_retry_at_most_twice_then_move_on(kind: FailureKind) -> None:
    retry = policy()

    decisions = [retry.decide(failure(kind), retries=n, slack=SLACK) for n in range(3)]

    assert [decision.action for decision in decisions] == [
        Action.RETRY,
        Action.RETRY,
        Action.NEXT_MODEL,
    ]


def test_a_backoff_that_does_not_fit_the_slack_moves_on() -> None:
    decision = policy().decide(failure(FailureKind.SERVER_ERROR), retries=0, slack=0.0)

    assert decision.action is Action.NEXT_MODEL


def test_backoff_is_full_jitter_under_a_doubling_cap() -> None:
    retry = policy(seed=7)

    waits = [[retry.backoff(attempt) for _ in range(200)] for attempt in range(5)]

    for attempt, samples in enumerate(waits):
        ceiling = min(4.0, 0.5 * 2**attempt)
        assert all(0 <= wait <= ceiling for wait in samples)
        assert max(samples) > ceiling * 0.9
    assert policy(seed=3).backoff(1) == policy(seed=3).backoff(1)


@pytest.mark.parametrize(
    ("kind", "decision"),
    [
        (FailureKind.NOT_FOUND, Decision(Action.DISABLE_MODEL)),
        (FailureKind.REFUSED, Decision(Action.PARK_PROVIDER, PROVIDER_PARK_SECONDS)),
        (FailureKind.INVALID_REQUEST, Decision(Action.INVALID_REQUEST)),
    ],
)
def test_final_failures_are_never_retried(kind: FailureKind, decision: Decision) -> None:
    assert policy().decide(failure(kind), retries=0, slack=SLACK) == decision


# The breaker.


def breaker(ticker: ManualTicker) -> Breaker:
    return Breaker(BreakerSettings(failures=5, open_seconds=30), ticker)


def test_a_breaker_opens_after_five_consecutive_failures() -> None:
    ticker = ManualTicker()
    endpoint = breaker(ticker)

    for _ in range(4):
        endpoint.failed()
    closed_after_four = endpoint.state
    endpoint.failed()

    assert closed_after_four is BreakerState.CLOSED
    assert endpoint.state is BreakerState.OPEN
    assert not endpoint.allow()
    assert endpoint.reopens_in() == 30


def test_a_success_resets_the_count_of_failures() -> None:
    endpoint = breaker(ManualTicker())
    for _ in range(4):
        endpoint.failed()

    endpoint.succeeded()
    for _ in range(4):
        endpoint.failed()

    assert endpoint.state is BreakerState.CLOSED


def test_half_open_lets_one_probe_through_and_closes_on_its_success() -> None:
    ticker = ManualTicker()
    endpoint = breaker(ticker)
    for _ in range(5):
        endpoint.failed()
    ticker.advance(30)

    first, second = endpoint.allow(), endpoint.allow()
    endpoint.succeeded()

    assert (first, second) == (True, False)
    assert endpoint.state is BreakerState.CLOSED
    assert endpoint.allow()


def test_a_failed_probe_opens_the_breaker_for_another_thirty_seconds() -> None:
    ticker = ManualTicker()
    endpoint = breaker(ticker)
    for _ in range(5):
        endpoint.failed()
    ticker.advance(30)

    assert endpoint.state is BreakerState.HALF_OPEN
    assert endpoint.allow()
    endpoint.failed()

    assert endpoint.state is BreakerState.OPEN
    assert endpoint.reopens_in() == 30


def test_a_released_probe_frees_the_half_open_breaker_for_the_next_call() -> None:
    ticker = ManualTicker()
    endpoint = breaker(ticker)
    for _ in range(5):
        endpoint.failed()
    ticker.advance(30)

    assert endpoint.allow()
    endpoint.released()

    assert endpoint.allow()


def test_breakers_are_one_per_endpoint() -> None:
    ticker = ManualTicker()
    breakers = Breakers(BreakerSettings(), ticker)
    for _ in range(5):
        breakers.of("groq", "openai/gpt-oss-120b").failed()

    assert breakers.state("groq", "openai/gpt-oss-120b") is BreakerState.OPEN
    assert breakers.state("groq", "qwen/qwen3.8-27b") is BreakerState.CLOSED
    assert breakers.state("workers_ai", "@cf/baai/bge-reranker-base") is BreakerState.CLOSED
    assert breakers.of("groq", "qwen/qwen3.8-27b").allow()
