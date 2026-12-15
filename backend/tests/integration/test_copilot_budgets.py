"""A run's budgets on the real graph: its route's calls and tokens, and its active time.

Time is virtual: the gateway and the run share a `ManualTicker` that moves only when a test moves
it (no jumps while a step waits on the database), and each of the fake model's agent replies
takes the same number of seconds of it.
"""

from collections.abc import AsyncIterator, Callable
from typing import Final

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.ai import ManualTicker
from testkit.copilot import J7_MESSAGE, TODAY, FakeActions, start_turn
from testkit.databases import Database
from testkit.rls import sessions_on
from verve.ai.copilot.budgets import PARTIAL_NOTICE, ROUTE_BUDGETS
from verve.ai.copilot.runtime.base import Finished, Interrupted
from verve.ai.copilot.state import Decision, DecisionKind, RouteKind, RunOutcome
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.providers import fake_agent
from verve.ai.llm.providers.base import ProviderCall, ProviderReply
from verve.core.clock import FrozenClock
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

BALANCE_QUESTION: Final = "How many casual leave days do I have left?"


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with sessions_on(company.app_url, FrozenClock(TODAY)) as made:
        yield made


@pytest.fixture
def ticker() -> ManualTicker:
    return ManualTicker(autojump=False)


def slow_replies(
    monkeypatch: pytest.MonkeyPatch, ticker: ManualTicker, seconds: float
) -> list[float]:
    """Make each of the fake's agent replies take `seconds`; return when each was asked for."""
    asked: list[float] = []
    reply: Callable[[ProviderCall], ProviderReply] = fake_agent.reply

    def slow(call: ProviderCall) -> ProviderReply:
        asked.append(ticker.monotonic())
        ticker.advance(seconds)
        return reply(call)

    monkeypatch.setattr(fake_agent, "reply", slow)
    return asked


@pytest.mark.parametrize(
    ("message", "route"),
    [("hello", RouteKind.DIRECT), (BALANCE_QUESTION, RouteKind.SINGLE)],
)
async def test_a_run_keeps_to_its_routes_budget(
    sessions: async_sessionmaker[AsyncSession],
    people: dict[Persona, Principal],
    message: str,
    route: RouteKind,
) -> None:
    turn = await start_turn(sessions, people[Persona.PRIYA], message, gateway=Gateway.fake())

    usage = turn.state.usage
    limits = ROUTE_BUDGETS[route]
    assert (usage.budget_calls, usage.budget_tokens) == (limits.calls, limits.tokens)
    assert usage.calls <= limits.calls
    assert usage.tokens <= limits.tokens
    assert turn.state.outcome is RunOutcome.ANSWERED


async def test_ninety_seconds_of_active_time_end_the_run_partial(
    sessions: async_sessionmaker[AsyncSession],
    people: dict[Persona, Principal],
    ticker: ManualTicker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = slow_replies(monkeypatch, ticker, 50.0)

    turn = await start_turn(
        sessions, people[Persona.PRIYA], BALANCE_QUESTION, gateway=Gateway.fake(ticker=ticker)
    )

    state = turn.state
    # The router at 0 s and the specialist's first round at 50 s; at 100 s no time is left.
    assert asked == [0.0, 50.0]
    [finding] = state.findings
    assert finding.stopped == "time"
    assert state.outcome is RunOutcome.PARTIAL
    assert [notice.text for notice in state.notices] == [PARTIAL_NOTICE]
    assert state.usage.active_ms == 100_000


async def test_waiting_for_an_approval_is_not_active_time(
    sessions: async_sessionmaker[AsyncSession],
    people: dict[Persona, Principal],
    ticker: ManualTicker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    staged = FakeActions()
    staged.install(monkeypatch)
    slow_replies(monkeypatch, ticker, 20.0)
    turn = await start_turn(
        sessions, people[Persona.PRIYA], J7_MESSAGE, gateway=Gateway.fake(ticker=ticker)
    )
    assert isinstance(turn.outcome, Interrupted)
    spent = turn.run.active.active_ms

    # An hour passes before the asker decides.
    ticker.advance(3_600)
    [action_id] = turn.outcome.proposal_ids
    staged.decisions[action_id] = Decision(decision=DecisionKind.APPROVE)
    outcome = await turn.resume()

    # The router, the specialist's one round (its proposal ends it) and the answer: 60 s, all
    # before the wait.
    assert spent == 60_000
    assert isinstance(outcome, Finished)
    assert outcome.state.outcome is RunOutcome.EXECUTED
    assert outcome.state.notices == []
    assert outcome.state.usage.active_ms == spent
