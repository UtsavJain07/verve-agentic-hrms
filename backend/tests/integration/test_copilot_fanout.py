"""The fan-out on the real graph: J8's two tasks, a crash in one of them, and what is spent.

J8 (Arjun: who is out next week, and does that break the on-call policy) plans a time task and a
knowledge task. Under the frozen clock they run one after the other, so a crash in the second
leaves the first one's finding saved and the resumed run does only the second. On the live
configuration they run at once, and a crash in one stops both; either way each task's finding is
kept once, in task order, and the usage the tasks add up is the run's.
"""

from collections.abc import AsyncIterator
from typing import Final

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.copilot import TODAY, GraphTurn, graph_turn, start_turn
from testkit.databases import Database
from testkit.rls import sessions_on
from verve.ai.copilot.models import RunEventType
from verve.ai.copilot.runtime.base import Finished
from verve.ai.copilot.state import RunOutcome
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.ledger import CallOperation, MemoryUsageSink
from verve.core.agent_faults import NO_AGENT_FAULTS, SimulatedCrash, parse_agent_faults
from verve.core.clock import FrozenClock
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

J8_MESSAGE: Final = "Who is out next week and does that break our on-call policy?"
CHAT_OPERATIONS: Final = {CallOperation.CHAT, CallOperation.STREAM, CallOperation.STRUCTURED}


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with sessions_on(company.app_url, FrozenClock(TODAY)) as made:
        yield made


def started(turn: GraphTurn, node: str) -> int:
    return sum(data["node"] == node for data in turn.run.of_type(RunEventType.NODE_STARTED))


async def crashed_then_resumed(
    sessions: async_sessionmaker[AsyncSession], principal: Principal, *, frozen: bool
) -> GraphTurn:
    turn = graph_turn(
        sessions,
        principal,
        J8_MESSAGE,
        gateway=Gateway.fake(),
        frozen=frozen,
        faults=parse_agent_faults("crash_in_node:knowledge"),
    )
    with pytest.raises(SimulatedCrash):
        await turn.start()
    # The process comes back without the fault, as after a restart.
    turn.run.injected = NO_AGENT_FAULTS
    assert isinstance(await turn.resume(), Finished)
    return turn


async def test_under_the_frozen_clock_a_resumed_fan_out_runs_only_the_unfinished_task(
    sessions: async_sessionmaker[AsyncSession], people: dict[Persona, Principal]
) -> None:
    turn = await crashed_then_resumed(sessions, people[Persona.ARJUN], frozen=True)

    assert started(turn, "specialist") == 1
    assert started(turn, "knowledge") == 2
    completed = turn.run.completed()
    assert completed.count("specialist:t1") == completed.count("knowledge:t2") == 1
    assert [finding.task_id for finding in turn.state.findings] == ["t1", "t2"]
    assert turn.state.outcome is RunOutcome.ANSWERED


async def test_on_the_live_configuration_a_crash_keeps_each_finding_once(
    sessions: async_sessionmaker[AsyncSession], people: dict[Persona, Principal]
) -> None:
    turn = await crashed_then_resumed(sessions, people[Persona.ARJUN], frozen=False)

    assert [finding.task_id for finding in turn.state.findings] == ["t1", "t2"]
    assert turn.state.outcome is RunOutcome.ANSWERED


async def test_the_runs_usage_is_what_its_steps_spent(
    sessions: async_sessionmaker[AsyncSession], people: dict[Persona, Principal]
) -> None:
    ledger = MemoryUsageSink()

    turn = await start_turn(
        sessions, people[Persona.ARJUN], J8_MESSAGE, gateway=Gateway.fake(sink=ledger)
    )

    chats = [call for call in ledger.calls if call.operation in CHAT_OPERATIONS]
    usage = turn.state.usage
    assert usage.calls == len(chats) == 5
    assert usage.tokens_in == sum(call.tokens_in for call in chats)
    assert usage.tokens_out == sum(call.tokens_out for call in chats)
    reported = [len(data["calls"]) for data in turn.run.of_type(RunEventType.NODE_COMPLETED)]
    assert sum(reported) == usage.calls
    # The budget's own count agrees: route, plan, the time task's two rounds (its tool, then
    # done), and the answer; the knowledge task searches without a model call.
    assert turn.run.budget.calls == usage.calls
