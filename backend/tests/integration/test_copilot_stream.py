"""A run's event stream: resumable after any event, never losing or repeating one.

A client that drops its stream 20 times at random points of a long run and comes back after the
last event it has gets every event exactly once, in order. Over HTTP the events carry their number
as the SSE id; `Last-Event-ID` (or `?after=`) starts after it; the stream ends after the run's last
event, or after its lifetime with pings in its silences; a viewer other than the asker gets pay
details masked, and anyone who may not read the run gets 404.
"""

import functools
import random
import uuid
from contextlib import aclosing
from typing import Final

import httpx
import pytest
from fastapi import routing

from testkit import bearer
from testkit.copilot_runs import (
    CASUAL,
    Script,
    api_of,
    ask,
    copilot_on,
    events_of,
    types_of,
    user_context,
)
from testkit.databases import Database
from testkit.rls import persona_principals
from verve.ai.copilot import router, runs
from verve.ai.copilot.events import HIDDEN_PAY
from verve.ai.copilot.stream import stream_events
from verve.core.broker import MemoryBroker
from verve.modules.identity.schemas import Persona

DISCONNECTS: Final = 20
# More events than 20 connections of at most 3 events each can hold, so every drop is mid-run.
LONG: Final = Script(sentences=60, sentence_pause=0.005)
PAYSLIPS: Final = Script(reads=[("list_my_payslips", {})])


async def test_twenty_random_disconnects_lose_nothing_and_repeat_nothing(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    pick = random.Random(7)
    broker = MemoryBroker()
    seen: list[int] = []
    kinds: list[str] = []
    drops = 0
    async with copilot_on(company, script=LONG, broker=broker) as test:
        run_id = await ask(test.sessions, priya, "A long answer, please")
        await test.copilot.supervisor.start()
        test.copilot.supervisor.nudge()
        while not kinds or kinds[-1] != "run.completed":
            room = pick.randint(1, 3) if drops < DISCONNECTS else None
            stream = stream_events(
                test.sessions,
                user_context(priya),
                test.deps.events,
                run_id,
                after=seen[-1] if seen else 0,
                asker_id=priya.user_id,
                broker=broker,
                ticker=test.deps.ticker,
            )
            async with aclosing(stream) as events:
                async for event in events:
                    if event.id is None:  # the comment that opens every stream
                        continue
                    seen.append(int(event.id))
                    kinds.append(str(event.event))
                    if room is None:
                        continue
                    room -= 1
                    if room == 0:
                        drops += 1
                        break

    assert drops == DISCONNECTS
    assert seen == [seq for seq, _, _ in events_of(company, run_id)]
    assert kinds == types_of(company, run_id)
    assert kinds.count("answer.delta") == LONG.sentences


async def test_the_stream_starts_after_the_last_event_id_and_ends_at_the_runs_end(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        run_id = await ask(test.sessions, priya)
        await runs.execute_turn(test.deps, run_id)
        headers = bearer(app, priya)
        from_header = await api.get(events_url(run_id), headers=headers | {"Last-Event-ID": "3"})
        from_query = await api.get(events_url(run_id), params={"after": 5}, headers=headers)
        everything = await api.get(events_url(run_id), headers=headers)
    last = len(events_of(company, run_id))

    assert from_header.status_code == 200
    assert from_header.headers["content-type"].startswith("text/event-stream")
    assert ids_in(from_header) == list(range(4, last + 1))
    assert ids_in(from_query) == list(range(6, last + 1))
    assert ids_in(everything) == list(range(1, last + 1))
    first, *_ = blocks_of(everything)
    assert first == [": connected", "retry: 3000"]
    assert {"event: run.completed", f"id: {last}"} <= set(blocks_of(everything)[-1])


async def test_a_quiet_stream_gets_pings_and_ends_after_its_lifetime(
    company: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    monkeypatch.setattr(routing, "_PING_INTERVAL", 0.1)
    monkeypatch.setattr(router, "stream_events", functools.partial(stream_events, lifetime=0.5))
    leave = Script(writes=[("request_leave", CASUAL)])
    async with copilot_on(company, script=leave) as test, api_of(company, test) as (app, api):
        run_id = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
        await runs.execute_turn(test.deps, run_id)
        last = len(events_of(company, run_id))
        waiting = await api.get(
            events_url(run_id), headers=bearer(app, priya) | {"Last-Event-ID": str(last)}
        )

    assert waiting.status_code == 200
    assert ids_in(waiting) == []
    assert [": ping"] in blocks_of(waiting)


async def test_only_the_asker_sees_pay_details_and_others_get_404(company: Database) -> None:
    people = persona_principals(company.owner_url)
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    async with copilot_on(company, script=PAYSLIPS) as test, api_of(company, test) as (app, api):
        run_id = await ask(test.sessions, priya, "My payslips")
        await runs.execute_turn(test.deps, run_id)
        own = await api.get(events_url(run_id), headers=bearer(app, priya))
        admin = await api.get(events_url(run_id), headers=bearer(app, kabir))
        others = [
            await api.get(events_url(run_id), headers=bearer(app, people[persona]))
            for persona in (Persona.ARJUN, Persona.MEERA)
        ]

    assert ids_in(admin) == ids_in(own)
    assert HIDDEN_PAY not in own.text
    assert f'"summary":"{HIDDEN_PAY}"' in admin.text
    assert '"args":{}' in admin.text
    assert [other.status_code for other in others] == [404, 404]


def events_url(run_id: uuid.UUID) -> str:
    return f"/api/v1/copilot/runs/{run_id}/events"


def blocks_of(response: httpx.Response) -> list[list[str]]:
    """The stream's messages, each as its lines."""
    return [block.splitlines() for block in response.text.split("\n\n") if block.strip()]


def ids_in(response: httpx.Response) -> list[int]:
    return [
        int(line.removeprefix("id: "))
        for block in blocks_of(response)
        for line in block
        if line.startswith("id: ")
    ]
