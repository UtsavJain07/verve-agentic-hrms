"""Replays: a run resumed from one of its checkpoints in a new conversation, where nothing executes.

The replay is the viewer's own run, marked with the run it replays and the checkpoint it starts
from, in a conversation titled "Replay of ...". It goes on from that checkpoint as the source did,
except that its tools are answered from the source's recorded results (pay details hidden from
anyone but the asker) and its proposals are shown as not executable, never staged.
"""

import uuid
from typing import Final

import pytest

from testkit.copilot_runs import (
    CASUAL,
    Harness,
    Script,
    actions_of,
    as_user,
    ask,
    copilot_on,
    events_of,
    status_of,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import inspector, runs
from verve.ai.copilot.events import HIDDEN_PAY
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.ai.copilot.schemas import Run
from verve.core.errors import NotFound, ValidationFailed
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

READS: Final = Script(reads=[("get_leave_balances", {}), ("list_my_payslips", {})])
LEAVE: Final = Script(writes=[("request_leave", CASUAL)], sentences=2)
REPLAYED: Final = "SELECT entity_id, after FROM audit.audit_log WHERE action = 'agent_run.replayed'"
TITLE_OF: Final = (
    "SELECT t.title FROM ai.agent_threads t JOIN ai.agent_runs r ON r.thread_id = t.id "
    "WHERE r.id = %s"
)
SANDBOX_SENTENCE: Final = "This is a replay, so the prepared action is not executable here."


@pytest.mark.parametrize(
    ("checkpoint", "ran"),
    [
        # The first listed checkpoint, the run's input: the replay starts at the entry step.
        (0, {"load_context": 1, "specialist": 1, "respond_direct": 1, "verify": 1}),
        # The one after `load_context`.
        (1, {"specialist": 1, "respond_direct": 1, "verify": 1}),
    ],
)
async def test_a_replay_answers_its_tools_from_the_recorded_results(
    company: Database, checkpoint: int, ran: dict[str, int]
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=READS) as test:
        source = await ask(test.sessions, priya, "My balances and payslips")
        await runs.execute_turn(test.deps, source)
        loaded = (await test.runtime.history(source))[checkpoint]
        replay = await replay_of(test, priya, source, loaded.id)
        await runs.execute_turn(test.deps, replay.id)
        steps = test.runtime.steps_of(replay.id)

    assert replay.sandbox_of == source
    assert replay.status is RunStatus.QUEUED
    assert status_of(company, replay.id) is RunStatus.COMPLETED
    assert steps == ran
    assert returned(company, replay.id) == returned(company, source)
    assert fetch_all(company.owner_url, TITLE_OF, (replay.id,)) == [
        ("Replay of My balances and payslips",)
    ]
    assert fetch_all(company.owner_url, REPLAYED, ()) == [
        (replay.id, {"sandbox_of": str(source), "forked_from": loaded.id})
    ]
    ((forked_from,),) = fetch_all(
        company.owner_url, "SELECT forked_from FROM ai.agent_runs WHERE id = %s", (replay.id,)
    )
    assert forked_from == loaded.id


async def test_an_admins_replay_gets_the_pay_details_hidden(company: Database) -> None:
    people = persona_principals(company.owner_url)
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    async with copilot_on(company, script=READS) as test:
        source = await ask(test.sessions, priya, "My balances and payslips")
        await runs.execute_turn(test.deps, source)
        _, loaded, *_ = await test.runtime.history(source)
        replay = await replay_of(test, kabir, source, loaded.id)
        await runs.execute_turn(test.deps, replay.id)

    ((owner,),) = fetch_all(
        company.owner_url, "SELECT user_id FROM ai.agent_runs WHERE id = %s", (replay.id,)
    )
    assert owner == kabir.user_id
    balances, payslips = returned(company, replay.id)
    assert balances == returned(company, source)[0]
    assert payslips == HIDDEN_PAY
    assert returned(company, source)[1] != HIDDEN_PAY


async def test_a_replayed_proposal_is_never_staged(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=LEAVE) as test:
        source = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
        await runs.execute_turn(test.deps, source)
        history = await test.runtime.history(source)
        (before_answer,) = [view for view in history if view.next == ["respond_direct"]]
        replay = await replay_of(test, priya, source, before_answer.id)
        await runs.execute_turn(test.deps, replay.id)
        steps = test.runtime.steps_of(replay.id)

    assert steps == {"respond_direct": 1, "verify": 1, "stage_proposals": 1}
    assert status_of(company, replay.id) is RunStatus.COMPLETED
    assert actions_of(company, replay.id) == []
    ((action_id, status),) = actions_of(company, source)
    assert status is ActionStatus.PROPOSED
    assert status_of(company, source) is RunStatus.WAITING_APPROVAL
    answer = [
        data["text"] for _, kind, data in events_of(company, replay.id) if kind == "answer.delta"
    ]
    assert answer == ["Sentence 1.", "Sentence 2.", SANDBOX_SENTENCE]
    assert action_id not in {action for action, _ in actions_of(company, replay.id)}


async def test_a_replay_needs_a_checkpoint_of_a_run_the_viewer_may_read(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    priya = people[Persona.PRIYA]
    async with copilot_on(company) as test:
        source = await ask(test.sessions, priya)
        await runs.execute_turn(test.deps, source)
        first, *_ = await test.runtime.history(source)
        with pytest.raises(ValidationFailed):
            await replay_of(test, priya, source, "no-such-checkpoint")
        for persona in (Persona.ARJUN, Persona.MEERA):
            with pytest.raises(NotFound):
                await replay_of(test, people[persona], source, first.id)

    assert fetch_all(company.owner_url, REPLAYED, ()) == []
    ((count,),) = fetch_all(company.owner_url, "SELECT count(*) FROM ai.agent_runs", ())
    assert count == 1


async def replay_of(test: Harness, viewer: Principal, source: uuid.UUID, checkpoint_id: str) -> Run:
    async with as_user(test.sessions, viewer) as session:
        return await inspector.fork_for_replay(
            session, viewer, source, checkpoint_id, deps=test.deps
        )


def returned(company: Database, run_id: uuid.UUID) -> list[str]:
    """The summaries of a run's tool results, in order."""
    return [
        str(data["summary"])
        for _, kind, data in events_of(company, run_id)
        if kind == "tool.returned"
    ]
