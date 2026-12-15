"""Conversations: listed and read by their asker alone, deleted with everything of theirs.

Deleting a conversation cancels its open run first (so its proposal leaves the inbox), then
removes its runs, their events, actions and checkpoints, and the replays of its runs; the
nightly prune does the same for conversations untouched for the retention period, and keeps the
rest.
"""

import uuid
from datetime import timedelta
from typing import Final

import pytest

from testkit.copilot_runs import (
    CASUAL,
    TODAY,
    Harness,
    Script,
    actions_of,
    as_user,
    ask,
    copilot_on,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import inspector, runs, threads
from verve.ai.copilot.models import RunStatus
from verve.core.clock import FrozenClock
from verve.core.context import system_context
from verve.core.db import transaction
from verve.core.errors import NotFound
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

LEAVE: Final = Script(writes=[("request_leave", CASUAL)])
CHECKPOINTS: Final = "SELECT count(*) FROM langgraph.checkpoints WHERE thread_id = %s"
WRITES: Final = "SELECT count(*) FROM langgraph.checkpoint_writes WHERE thread_id = %s"
RUN_ROWS: Final = "SELECT count(*) FROM ai.agent_runs WHERE id = %s"
EVENT_ROWS: Final = "SELECT count(*) FROM ai.agent_events WHERE run_id = %s"
APPROVAL_OF: Final = "SELECT status FROM app.approvals WHERE subject_id = %s"
THREAD_OF: Final = "SELECT thread_id FROM ai.agent_runs WHERE id = %s"


async def test_conversations_are_listed_newest_first_for_their_asker_only(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    async with copilot_on(company) as test:
        older = await ask(test.sessions, priya, "First question")
        await runs.execute_turn(test.deps, older)
        newer = await ask(test.sessions, priya, "Second question")
        async with as_user(test.sessions, priya) as session:
            listed, cursor = await threads.list_threads(session, priya, cursor=None, limit=20)
            body = await threads.thread_body(session, priya, thread_of(company, older))
        async with as_user(test.sessions, kabir) as session:
            others, _ = await threads.list_threads(session, kabir, cursor=None, limit=20)
        with pytest.raises(NotFound):
            async with as_user(test.sessions, kabir) as session:
                await threads.thread_body(session, kabir, thread_of(company, older))

    assert [item.id for item in listed] == [thread_of(company, newer), thread_of(company, older)]
    assert [item.title for item in listed] == ["Second question", "First question"]
    assert listed[0].open_run_id == newer
    assert listed[1].open_run_id is None
    assert cursor is None
    assert others == []
    assert [message.content for message in body.messages] == ["First question", "Sentence 1."]
    assert [run.id for run in body.runs] == [older]


async def test_deleting_a_conversation_cancels_its_run_and_removes_its_checkpoints(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=LEAVE) as test:
        run_id = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
        await runs.execute_turn(test.deps, run_id)
        ((action_id, _),) = actions_of(company, run_id)
        history = await test.runtime.history(run_id)
        (before_answer,) = [view for view in history if view.next == ["respond_direct"]]
        replay = await replay_of(test, priya, run_id, before_answer.id)
        await runs.execute_turn(test.deps, replay)
        for kept in (run_id, replay):
            assert counts(company, kept) == (1, 1)
            assert checkpoint_count(company, kept) > 0

        async with as_user(test.sessions, priya) as session:
            await threads.delete_thread(session, priya, thread_of(company, run_id))

    for gone in (run_id, replay):
        assert counts(company, gone) == (0, 0)
        assert checkpoint_count(company, gone) == 0
    assert fetch_all(company.owner_url, APPROVAL_OF, (action_id,)) == [("cancelled",)]


async def test_the_prune_deletes_only_conversations_untouched_since_the_cutoff(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    clock = FrozenClock(TODAY)
    async with copilot_on(company, script=LEAVE, clock=clock) as test:
        stale = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
        await runs.execute_turn(test.deps, stale)
        ((action_id, _),) = actions_of(company, stale)
        clock.advance(timedelta(days=31))
        fresh = await ask(test.sessions, priya, "Hello again")
        cutoff = clock.now() - timedelta(days=30)
        async with transaction(test.sessions, system_context("tests")) as session:
            pruned = await threads.prune_threads(session, cutoff)
        async with transaction(test.sessions, system_context("tests")) as session:
            again = await threads.prune_threads(session, cutoff)

    assert (pruned, again) == (1, 0)
    assert counts(company, stale) == (0, 0)
    assert checkpoint_count(company, stale) == 0
    assert fetch_all(company.owner_url, APPROVAL_OF, (action_id,)) == [("cancelled",)]
    assert counts(company, fresh) == (1, 1)
    ((status,),) = fetch_all(
        company.owner_url, "SELECT status FROM ai.agent_runs WHERE id = %s", (fresh,)
    )
    assert RunStatus(status) is RunStatus.QUEUED


async def replay_of(
    test: Harness, viewer: Principal, source: uuid.UUID, checkpoint_id: str
) -> uuid.UUID:
    async with as_user(test.sessions, viewer) as session:
        replay = await inspector.fork_for_replay(
            session, viewer, source, checkpoint_id, deps=test.deps
        )
    return replay.id


def thread_of(company: Database, run_id: uuid.UUID) -> uuid.UUID:
    ((thread_id,),) = fetch_all(company.owner_url, THREAD_OF, (run_id,))
    return uuid.UUID(str(thread_id))


def counts(company: Database, run_id: uuid.UUID) -> tuple[int, int]:
    """Whether the run's row is there, and whether any of its events are."""
    ((run_rows,),) = fetch_all(company.owner_url, RUN_ROWS, (run_id,))
    ((event_rows,),) = fetch_all(company.owner_url, EVENT_ROWS, (run_id,))
    return int(run_rows), min(int(event_rows), 1)


def checkpoint_count(company: Database, run_id: uuid.UUID) -> int:
    ((saved,),) = fetch_all(company.owner_url, CHECKPOINTS, (str(run_id),))
    ((written,),) = fetch_all(company.owner_url, WRITES, (str(run_id),))
    return int(saved) + int(written)
