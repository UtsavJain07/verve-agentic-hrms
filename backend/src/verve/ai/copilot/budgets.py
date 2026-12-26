"""What a run may spend: chat calls and tokens per route, output caps per step, active time.

A run starts with the multi route's budget for its routing call, then keeps what it spent and
narrows to its route's limits. A route with the analytics specialist gets one call and 3,000
tokens more (`widen_for_analytics`): `ask_data` drafts its SQL inside the tool, on the run's
budget, with a catalogue of about 1,500 tokens. Each step's calls are capped in output tokens,
which is what makes the routes fit: the gateway counts a call's input plus its cap against the
budget. Active time runs on the ticker and leaves out the time a run waits for an approval.

The numbers are provisional until the providers' rate limits are read again; they live here, in
code, not in configuration.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from verve.ai.copilot.state import NodeName, RouteKind, RunUsage
from verve.ai.llm.budgets import RunBudget
from verve.core.clock import Ticker


@dataclass(frozen=True, slots=True)
class RouteBudget:
    """The limits of one route.

    Attributes:
        calls: The most chat calls, repairs and regenerations included.
        tokens: The most tokens, in and out.
        output_caps: The most output tokens of each step's calls (a specialist's per round).
    """

    calls: int
    tokens: int
    output_caps: Mapping[NodeName, int]


ROUTE_OUTPUT_CAP: Final = 160
SPECIALIST_OUTPUT_CAP: Final = 220
ROUTE_BUDGETS: Final[Mapping[RouteKind, RouteBudget]] = MappingProxyType(
    {
        RouteKind.DIRECT: RouteBudget(
            calls=2,
            tokens=3000,
            output_caps=MappingProxyType(
                {NodeName.ROUTE: ROUTE_OUTPUT_CAP, NodeName.RESPOND_DIRECT: 360}
            ),
        ),
        RouteKind.SINGLE: RouteBudget(
            calls=5,
            tokens=6000,
            output_caps=MappingProxyType(
                {
                    NodeName.ROUTE: ROUTE_OUTPUT_CAP,
                    NodeName.SPECIALIST: SPECIALIST_OUTPUT_CAP,
                    NodeName.SYNTHESIZE: 480,
                }
            ),
        ),
        RouteKind.MULTI: RouteBudget(
            calls=10,
            tokens=12_000,
            output_caps=MappingProxyType(
                {
                    NodeName.ROUTE: ROUTE_OUTPUT_CAP,
                    NodeName.PLAN: 300,
                    NodeName.SPECIALIST: SPECIALIST_OUTPUT_CAP,
                    NodeName.SYNTHESIZE: 640,
                }
            ),
        ),
    }
)
# The budget a run starts with, for its routing call: the largest route's.
START_BUDGET: Final = ROUTE_BUDGETS[RouteKind.MULTI]
# Every step's output cap, by route.
OUTPUT_CAPS: Final[Mapping[RouteKind, Mapping[NodeName, int]]] = MappingProxyType(
    {route: budget.output_caps for route, budget in ROUTE_BUDGETS.items()}
)
# What a route with the analytics specialist gets over its own limits: the SQL call `ask_data`
# makes inside the tool (its output capped at 500 tokens).
ANALYTICS_EXTRA_CALLS: Final = 1
ANALYTICS_EXTRA_TOKENS: Final = 3000
DEFAULT_ACTIVE_SECONDS: Final = 90.0
# The notice of an answer cut short by the budget or the run's time.
PARTIAL_NOTICE: Final = "This answer is partial: the run reached its limit."


def start_budget() -> RunBudget:
    """Return the budget a new run starts with, for its routing call."""
    return RunBudget(max_calls=START_BUDGET.calls, max_tokens=START_BUDGET.tokens)


def output_cap(route: RouteKind | None, node: NodeName) -> int:
    """Return a step's output cap on a route; before routing, the router's.

    Raises:
        ValueError: If the route gives the step no model call.
    """
    caps = OUTPUT_CAPS[route or RouteKind.MULTI]
    if node not in caps:
        raise ValueError(f"The {route} route makes no {node} call.")
    return caps[node]


def narrow(budget: RunBudget, route: RouteKind) -> None:
    """Narrow a run's budget to its route's limits, keeping what it spent."""
    limits = ROUTE_BUDGETS[route]
    budget.narrow(limits.calls, limits.tokens)


def widen_for_analytics(budget: RunBudget, route: RouteKind) -> None:
    """Give a route with the analytics specialist its extra call and tokens.

    The limits become the route's plus the extra, so widening twice (two analytics tasks, or a
    resumed run) gives the same limits; what was spent is kept.
    """
    limits = ROUTE_BUDGETS[route]
    budget.max_calls = limits.calls + ANALYTICS_EXTRA_CALLS
    budget.max_tokens = limits.tokens + ANALYTICS_EXTRA_TOKENS


def restore(budget: RunBudget, usage: RunUsage) -> None:
    """Bring a resumed run's new budget up to what its state says it spent and may spend."""
    budget.calls = max(budget.calls, usage.calls)
    budget.tokens = max(budget.tokens, usage.tokens)
    budget.narrow(usage.budget_calls or budget.max_calls, usage.budget_tokens or budget.max_tokens)


class ActiveTime:
    """The time a run spends working, summed over its segments, on the ticker.

    A segment starts when the run is claimed or resumed and stops when it ends or waits for an
    approval.

    Args:
        ticker: The time source.
        limit_seconds: The most active time the run may spend.
        spent_ms: Active time spent in earlier segments.
    """

    def __init__(
        self, ticker: Ticker, *, limit_seconds: float = DEFAULT_ACTIVE_SECONDS, spent_ms: int = 0
    ) -> None:
        self._ticker = ticker
        self.limit_seconds = limit_seconds
        self._spent = spent_ms / 1000
        self._started: float | None = None

    def start(self) -> None:
        """Start a segment (nothing if one is running)."""
        if self._started is None:
            self._started = self._ticker.monotonic()

    def stop(self) -> None:
        """Stop the running segment, adding it to the time spent."""
        if self._started is not None:
            self._spent += self._ticker.monotonic() - self._started
            self._started = None

    @property
    def spent_seconds(self) -> float:
        """The active time so far, the running segment included."""
        running = 0.0 if self._started is None else self._ticker.monotonic() - self._started
        return self._spent + running

    @property
    def active_ms(self) -> int:
        """The active time so far, in whole milliseconds."""
        return round(self.spent_seconds * 1000)

    @property
    def remaining_seconds(self) -> float:
        """The active time left; 0 once the limit is reached."""
        return max(self.limit_seconds - self.spent_seconds, 0.0)

    @property
    def expired(self) -> bool:
        """Whether the run has used all its active time."""
        return self.remaining_seconds <= 0

    def deadline(self) -> float:
        """Return when the run's time runs out, as a ticker reading (a request's `deadline`)."""
        return self._ticker.monotonic() + self.remaining_seconds
