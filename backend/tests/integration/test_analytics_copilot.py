"""Vera's analytics route on the fake model, against a copy of the demo company.

The attrition question routes to the analytics specialist, which calls `ask_data` once; a `chart`
event follows the tool's `tool.returned` and comes before the answer, the answer's numbers come
from the result, and the run keeps to its budget (its route's plus the analytics extension). A
payroll answer is sensitive; a manager never gets one. The analytics tools bind per role.
"""

import dataclasses
import uuid
from collections.abc import AsyncIterator
from typing import Final

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.analytics import analytics_sessions_on
from testkit.copilot import (
    TODAY,
    GraphTurn,
    Harness,
    MemoryCheckpointStore,
    asker_state,
    tool_context,
)
from testkit.databases import Database
from testkit.rls import sessions_on
from verve.ai.copilot import budgets
from verve.ai.copilot.graph import build_runtime
from verve.ai.copilot.models import RunEventType
from verve.ai.copilot.schemas import CHART_ROWS_MAX
from verve.ai.copilot.state import RouteKind, RunOutcome
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.ledger import MemoryUsageSink
from verve.ai.llm.types import Purpose
from verve.ai.tools.base import Specialist
from verve.ai.tools.registry import REGISTRY
from verve.core.clock import FrozenClock
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

ATTRITION: Final = "Attrition by department, last two quarters"
# Leavers by department in the last two complete quarters: two people left, the rest read 0.
LEAVERS: Final = [
    ["Engineering", 1],
    ["Finance", 1],
    ["Customer Success", 0],
    ["Design", 0],
    ["Operations", 0],
    ["People Ops", 0],
    ["Product", 0],
    ["Sales", 0],
]
PAYROLL: Final = "Payroll cost by department last quarter"
FRONT: Final = ["load_context", "guard_in", "route"]
ANALYTICS_TOOLS: Final = {"ask_data", "get_dashboard"}


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with sessions_on(company.app_url, FrozenClock(TODAY)) as made:
        yield made


@pytest.fixture
async def analytics(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with analytics_sessions_on(company.app_url) as made:
        yield made


async def run_turn(
    sessions: async_sessionmaker[AsyncSession],
    analytics: async_sessionmaker[AsyncSession],
    principal: Principal,
    message: str,
    gateway: Gateway,
) -> GraphTurn:
    """Run a turn on the graph as the executor would, with the analytics sessions."""
    run_id = uuid.uuid4()
    ctx = dataclasses.replace(
        tool_context(sessions, principal, gateway=gateway, run_id=run_id),
        analytics_sessions=analytics,
    )
    turn = GraphTurn(
        build_runtime(MemoryCheckpointStore(), frozen=True),
        Harness(ctx, gateway.ticker),
        asker_state(principal, message, run_id=run_id),
    )
    await turn.start()
    return turn


def positions(turn: GraphTurn, kind: str) -> list[int]:
    return [index for index, event in enumerate(turn.run.events) if event.type == kind]


async def test_j10_routes_to_analytics_and_charts_before_the_answer(
    sessions: async_sessionmaker[AsyncSession],
    analytics: async_sessionmaker[AsyncSession],
    people: dict[Persona, Principal],
) -> None:
    sink = MemoryUsageSink()

    turn = await run_turn(
        sessions, analytics, people[Persona.MEERA], ATTRITION, Gateway.fake(sink=sink)
    )

    state = turn.state
    assert turn.run.completed() == [*FRONT, "specialist:t1", "synthesize", "verify"]
    assert state.route is not None
    assert (state.route.route, state.route.specialists) == (
        RouteKind.SINGLE,
        [Specialist.ANALYTICS],
    )
    assert [data["tool"] for data in turn.run.of_type(RunEventType.TOOL_CALLED)] == ["ask_data"]
    [chart] = turn.run.of_type(RunEventType.CHART)
    assert chart["task_id"] == "t1"
    assert chart["question"] == ATTRITION
    assert chart["chart"]["type"] == "bar"
    assert chart["rows"] == LEAVERS
    assert chart["row_count"] == len(LEAVERS)
    assert len(chart["rows"]) <= CHART_ROWS_MAX
    assert [column["name"] for column in chart["columns"]] == ["department", "leavers"]
    [returned] = positions(turn, RunEventType.TOOL_RETURNED)
    [charted] = positions(turn, RunEventType.CHART)
    assert charted == returned + 1
    assert charted < min(positions(turn, RunEventType.ANSWER_DELTA))
    assert not turn.run.events[charted].sensitive
    assert state.outcome is RunOutcome.ANSWERED
    assert "Engineering" in turn.run.answer()
    sql_calls = [call for call in sink.calls if call.purpose is Purpose.SQL]
    assert [call.run_id for call in sql_calls] == [state.run_id]
    single = budgets.ROUTE_BUDGETS[RouteKind.SINGLE]
    assert (turn.run.budget.max_calls, turn.run.budget.max_tokens) == (
        single.calls + budgets.ANALYTICS_EXTRA_CALLS,
        single.tokens + budgets.ANALYTICS_EXTRA_TOKENS,
    )
    # The route, the specialist's one round, the SQL inside `ask_data` and the answer.
    assert turn.run.budget.calls == 4
    assert turn.run.budget.tokens <= turn.run.budget.max_tokens


async def test_a_payroll_answer_for_hr_is_sensitive(
    sessions: async_sessionmaker[AsyncSession],
    analytics: async_sessionmaker[AsyncSession],
    people: dict[Persona, Principal],
) -> None:
    turn = await run_turn(sessions, analytics, people[Persona.MEERA], PAYROLL, Gateway.fake())

    [returned] = positions(turn, RunEventType.TOOL_RETURNED)
    [charted] = positions(turn, RunEventType.CHART)
    assert turn.run.events[returned].sensitive
    assert turn.run.events[charted].sensitive
    assert turn.run.events[charted].data["row_count"] > 0


async def test_a_manager_never_gets_a_payroll_result(
    sessions: async_sessionmaker[AsyncSession],
    analytics: async_sessionmaker[AsyncSession],
    people: dict[Persona, Principal],
) -> None:
    turn = await run_turn(sessions, analytics, people[Persona.ARJUN], PAYROLL, Gateway.fake())

    assert turn.run.of_type(RunEventType.CHART) == []
    results = [result for finding in turn.state.findings for result in finding.tool_results]
    assert [result.tool for result in results] == ["ask_data"]
    assert not any(result.ok for result in results)
    assert all("payroll_monthly" not in result.data.get("views", []) for result in results)


@pytest.mark.parametrize(
    ("persona", "bound"),
    [
        (Persona.PRIYA, set()),
        (Persona.ARJUN, ANALYTICS_TOOLS),
        (Persona.MEERA, ANALYTICS_TOOLS),
        (Persona.ROHAN, ANALYTICS_TOOLS),
        (Persona.KABIR, ANALYTICS_TOOLS),
    ],
)
def test_the_analytics_tools_bind_per_role(
    people: dict[Persona, Principal], persona: Persona, bound: set[str]
) -> None:
    tools = {tool.name for tool in REGISTRY.bind(people[persona], Specialist.ANALYTICS)}

    assert tools == bound


def test_every_employee_binds_no_analytics_tool() -> None:
    someone = Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)

    assert not REGISTRY.bind(someone, Specialist.ANALYTICS)
