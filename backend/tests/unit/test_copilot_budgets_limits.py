"""What a run may spend: the routes' budgets, narrowing, restoring, and active time."""

import pytest

from testkit.ai import ManualTicker
from verve.ai.copilot import budgets
from verve.ai.copilot.state import NodeName, RouteKind, RunUsage
from verve.ai.llm.budgets import RunBudget


def test_the_routes_budgets() -> None:
    limits = {
        route: (budget.calls, budget.tokens, dict(budget.output_caps))
        for route, budget in budgets.ROUTE_BUDGETS.items()
    }

    assert limits == {
        RouteKind.DIRECT: (2, 3000, {NodeName.ROUTE: 160, NodeName.RESPOND_DIRECT: 360}),
        RouteKind.SINGLE: (
            5,
            6000,
            {NodeName.ROUTE: 160, NodeName.SPECIALIST: 220, NodeName.SYNTHESIZE: 480},
        ),
        RouteKind.MULTI: (
            10,
            12_000,
            {
                NodeName.ROUTE: 160,
                NodeName.PLAN: 300,
                NodeName.SPECIALIST: 220,
                NodeName.SYNTHESIZE: 640,
            },
        ),
    }


def test_a_run_starts_with_the_largest_budget_then_narrows_to_its_route() -> None:
    budget = budgets.start_budget()
    budget.calls, budget.tokens = 1, 400

    budgets.narrow(budget, RouteKind.DIRECT)

    assert (budget.max_calls, budget.max_tokens) == (2, 3000)
    assert (budget.calls, budget.tokens) == (1, 400)
    assert not budget.exhausted


def test_narrowing_never_raises_a_limit() -> None:
    budget = RunBudget(max_calls=3, max_tokens=1000)

    budget.narrow(10, 12_000)

    assert (budget.max_calls, budget.max_tokens) == (3, 1000)
    with pytest.raises(ValueError, match="at least one"):
        budget.narrow(0, 10)


@pytest.mark.parametrize(
    ("route", "calls", "tokens"),
    [(RouteKind.SINGLE, 6, 9000), (RouteKind.MULTI, 11, 15_000)],
)
def test_a_route_with_analytics_gets_one_call_and_3000_tokens_more(
    route: RouteKind, calls: int, tokens: int
) -> None:
    budget = budgets.start_budget()
    budgets.narrow(budget, route)
    budget.calls, budget.tokens = 2, 1500

    budgets.widen_for_analytics(budget, route)
    budgets.widen_for_analytics(budget, route)

    assert (budgets.ANALYTICS_EXTRA_CALLS, budgets.ANALYTICS_EXTRA_TOKENS) == (1, 3000)
    assert (budget.max_calls, budget.max_tokens) == (calls, tokens)
    assert (budget.calls, budget.tokens) == (2, 1500)


def test_a_budget_is_exhausted_by_calls_or_tokens() -> None:
    by_calls = RunBudget(max_calls=2, max_tokens=1000)
    by_calls.calls = 2
    by_tokens = RunBudget(max_calls=2, max_tokens=1000)
    by_tokens.tokens = 1000

    assert by_calls.exhausted
    assert by_tokens.exhausted


def test_a_resumed_run_gets_back_what_it_spent_and_its_limits() -> None:
    budget = budgets.start_budget()
    usage = RunUsage(calls=3, tokens_in=2000, tokens_out=300, budget_calls=5, budget_tokens=6000)

    budgets.restore(budget, usage)

    assert (budget.calls, budget.tokens) == (3, 2300)
    assert (budget.max_calls, budget.max_tokens) == (5, 6000)


def test_output_caps_by_route_and_step() -> None:
    assert budgets.output_cap(None, NodeName.ROUTE) == 160
    assert budgets.output_cap(RouteKind.SINGLE, NodeName.SYNTHESIZE) == 480
    with pytest.raises(ValueError, match="makes no"):
        budgets.output_cap(RouteKind.DIRECT, NodeName.PLAN)


def test_active_time_leaves_out_the_wait_for_approval() -> None:
    ticker = ManualTicker()
    active = budgets.ActiveTime(ticker, limit_seconds=90)

    active.start()
    ticker.advance(30)
    active.stop()
    ticker.advance(3600)  # waiting for the asker's approval
    active.start()
    ticker.advance(20)

    assert active.active_ms == 50_000
    assert active.remaining_seconds == 40
    assert active.deadline() == ticker.monotonic() + 40
    ticker.advance(40)
    assert active.expired


def test_active_time_carries_over_earlier_segments() -> None:
    active = budgets.ActiveTime(ManualTicker(), limit_seconds=90, spent_ms=85_000)

    assert active.remaining_seconds == 5
