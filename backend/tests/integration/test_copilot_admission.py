"""Admission: at most `AGENT_MAX_ACTIVE_RUNS` runs at once; the rest wait their turn, told where.

With two slots, two people's runs hold them while two more people ask: the first of those is told
place 1 with an expected wait, the next place 2. When a slot frees, the run at place 1 takes it,
the supervisor's next announcement tells the one behind it moved up, and every run completes. The
supervisor's ticker moves only when the test moves it, so its announcements (at most every 5
seconds) come when the test says.
"""

import asyncio
import uuid
from typing import Any, Final

from testkit.ai import ManualTicker
from testkit.copilot_runs import (
    Script,
    ask,
    copilot_on,
    events_of,
    status_of,
    until,
    until_status,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.copilot.models import RunStatus
from verve.modules.identity.schemas import Persona

SLOTS: Final = 2
TIMES: Final = "SELECT started_at, ended_at FROM ai.agent_runs WHERE id = %s"


async def test_a_run_waits_for_a_free_slot_and_its_place_moves_up(company: Database) -> None:
    people = persona_principals(company.owner_url)
    holds = {"First": asyncio.Event(), "Second": asyncio.Event(), "Third": asyncio.Event()}
    ticker = ManualTicker(autojump=False)
    async with copilot_on(
        company, script=Script(holds=holds), max_active_runs=SLOTS, ticker=ticker
    ) as test:
        supervisor = test.copilot.supervisor
        await supervisor.start()
        first = await ask(test.sessions, people[Persona.PRIYA], "First")
        second = await ask(test.sessions, people[Persona.ARJUN], "Second")
        supervisor.nudge()
        await until_status(company, first, RunStatus.RUNNING)
        await until_status(company, second, RunStatus.RUNNING)

        third = await ask(test.sessions, people[Persona.MEERA], "Third")
        fourth = await ask(test.sessions, people[Persona.KABIR], "Fourth")
        assert places(company, third) == [(1, wait(1))]
        assert places(company, fourth) == [(2, wait(2))]
        await until(lambda: supervisor.executing == {first, second}, "the first two runs")

        holds["First"].set()
        await until_status(company, first, RunStatus.COMPLETED)
        await until_status(company, third, RunStatus.RUNNING)
        await until(lambda: supervisor.executing == {second, third}, "the third run's slot")
        # The supervisor's next round after 5 seconds tells the run behind its new place.
        ticker.advance(runs.ANNOUNCE_SECONDS)
        await until(lambda: len(places(company, fourth)) == SLOTS, "the fourth run's new place")
        assert status_of(company, fourth) is RunStatus.QUEUED
        holds["Second"].set()
        holds["Third"].set()
        for run_id in (second, third, fourth):
            await until_status(company, run_id, RunStatus.COMPLETED)

    assert places(company, third) == [(1, wait(1))]
    assert places(company, fourth) == [(2, wait(2)), (1, wait(1))]
    for run_id in (first, second, third, fourth):
        kinds = [kind for _, kind, _ in events_of(company, run_id)]
        assert kinds[-1] == "run.completed"
        assert "run.failed" not in kinds
    assert started(company, third) >= ended(company, first)
    # The second and third runs are released together: the fourth takes whichever slot frees first.
    assert started(company, fourth) >= min(ended(company, second), ended(company, third))


def places(company: Database, run_id: uuid.UUID) -> list[tuple[int, int]]:
    queued = [data for _, kind, data in events_of(company, run_id) if kind == "run.queued"]
    return [(data["position"], data["wait_seconds"]) for data in queued]


def wait(position: int) -> int:
    # Fewer than 5 completed runs: each counts as 10 seconds, over the two slots.
    return runs.wait_seconds(position, None, SLOTS)


def started(company: Database, run_id: uuid.UUID) -> Any:
    ((at, _),) = fetch_all(company.owner_url, TIMES, (run_id,))
    return at


def ended(company: Database, run_id: uuid.UUID) -> Any:
    ((_, at),) = fetch_all(company.owner_url, TIMES, (run_id,))
    return at
