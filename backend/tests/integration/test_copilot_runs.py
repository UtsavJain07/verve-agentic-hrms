"""A run's life on the seeded company: queued, executed, paused for decisions, cancelled.

Runs execute through the scripted graph of `testkit.copilot_runs`, on LangGraph with the real
checkpoint store, so every event, checkpoint and row is the one the app writes.
"""

import asyncio
from typing import Final

import pytest

from testkit.copilot_runs import (
    CASUAL,
    Script,
    actions_of,
    as_user,
    ask,
    copilot_on,
    events_of,
    status_of,
    types_of,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import actions, runs
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.ai.copilot.runtime.base import Finished, Interrupted
from verve.ai.copilot.schemas import ActionDecision, RunCreate, RunFeedbackIn
from verve.ai.copilot.state import DecisionKind
from verve.core.errors import NotFound
from verve.modules.identity.schemas import Persona

FIRST_TURN: Final = [
    "run.queued",
    "run.started",
    "node.started",
    "node.completed",
    "node.started",
    "node.completed",
    "node.started",
    "answer.delta",
    "node.completed",
    "node.started",
    "node.completed",
    "run.completed",
]
FIRST_STEPS: Final = ["load_context", "specialist", "respond_direct", "verify"]
LEAVE_BY_REF: Final = "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s"


def approve(action_id: object, digest: str) -> ActionDecision:
    return ActionDecision.model_validate(
        {"action_id": action_id, "decision": DecisionKind.APPROVE, "preview_sha256": digest}
    )


def digest_of(company: Database, action_id: object) -> str:
    ((digest,),) = fetch_all(
        company.owner_url, "SELECT preview_sha256 FROM ai.agent_actions WHERE id = %s", (action_id,)
    )
    return str(digest)


async def test_a_turn_goes_from_queued_to_completed_with_its_events_in_order(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test:
        run_id = await ask(test.sessions, priya, "Hello there")
        assert status_of(company, run_id) is RunStatus.QUEUED

        outcome = await runs.execute_turn(test.deps, run_id)

        checkpoints = await test.runtime.history(run_id)
    assert isinstance(outcome, Finished)
    assert status_of(company, run_id) is RunStatus.COMPLETED
    assert types_of(company, run_id) == FIRST_TURN
    events = events_of(company, run_id)
    assert [seq for seq, _, _ in events] == list(range(1, len(events) + 1))
    assert events[0][2] == {"position": 1, "wait_seconds": 5}
    assert events[1][2]["resumed"] is False
    assert events[-1][2]["outcome"] == "answered"
    ((answer, summary),) = fetch_all(
        company.owner_url,
        "SELECT m.content, t.summary FROM ai.agent_messages m JOIN ai.agent_threads t "
        "ON t.id = m.thread_id WHERE m.run_id = %s AND m.role = 'assistant'",
        (run_id,),
    )
    assert answer == "Sentence 1."
    assert summary == "Q: Hello there / A: Sentence 1."
    completed = [data["node"] for _, kind, data in events if kind == "node.completed"]
    assert completed == FIRST_STEPS
    assert [view.node for view in checkpoints] == ["input", *FIRST_STEPS]
    assert [view.next for view in checkpoints] == [[step] for step in FIRST_STEPS] + [[]]


async def test_a_run_executes_once(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test:
        run_id = await ask(test.sessions, priya)
        await runs.execute_turn(test.deps, run_id)

        with pytest.raises(NotFound):
            await runs.execute_turn(test.deps, run_id)

        assert test.runtime.started[run_id] == 1


async def test_a_proposal_waits_for_the_asker_and_then_executes_once(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=Script(writes=[("request_leave", CASUAL)])) as test:
        run_id = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
        paused = await runs.execute_turn(test.deps, run_id)
        assert isinstance(paused, Interrupted)
        assert status_of(company, run_id) is RunStatus.WAITING_APPROVAL
        ((action_id, status),) = actions_of(company, run_id)
        assert status is ActionStatus.PROPOSED
        assert types_of(company, run_id)[-1] == "approval.required"
        assert fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",)) == [(0,)]

        async with as_user(test.sessions, priya) as session:
            decided = await actions.decide_actions(
                session,
                priya,
                run_id,
                [approve(action_id, digest_of(company, action_id))],
                deps=test.deps,
            )
        assert decided.status is RunStatus.QUEUED
        done = await runs.execute_turn(test.deps, run_id)

        assert test.runtime.started[run_id] == 1
        assert test.runtime.resumed[run_id] == 1
    assert isinstance(done, Finished)
    assert status_of(company, run_id) is RunStatus.COMPLETED
    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXECUTED)]
    assert fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",)) == [(1,)]
    executed = [data for _, kind, data in events_of(company, run_id) if kind == "action.executed"]
    assert len(executed) == 1
    assert executed[0]["ok"] is True
    assert events_of(company, run_id)[-1][2]["outcome"] == "executed"


async def test_a_follow_up_waits_for_the_open_run_of_its_conversation(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test:
        async with as_user(test.sessions, priya) as session:
            started = await runs.start_thread(session, priya, RunCreate(message="First"))
        with pytest.raises(runs.RunActive):
            async with as_user(test.sessions, priya) as session:
                await runs.start_run(session, priya, started.thread.id, RunCreate(message="Second"))
        await runs.execute_turn(test.deps, started.run.id)
        async with as_user(test.sessions, priya) as session:
            follow_up = await runs.start_run(
                session, priya, started.thread.id, RunCreate(message="Second")
            )
        await runs.execute_turn(test.deps, follow_up.id)

    ((summary,),) = fetch_all(
        company.owner_url,
        "SELECT summary FROM ai.agent_threads WHERE id = %s",
        (started.thread.id,),
    )
    assert summary == "Q: First / A: Sentence 1.\nQ: Second / A: Sentence 1."


async def test_someone_else_cannot_follow_up_in_a_conversation(company: Database) -> None:
    people = persona_principals(company.owner_url)
    async with copilot_on(company) as test:
        async with as_user(test.sessions, people[Persona.PRIYA]) as session:
            started = await runs.start_thread(
                session, people[Persona.PRIYA], RunCreate(message="Mine")
            )
        with pytest.raises(NotFound):
            async with as_user(test.sessions, people[Persona.MEERA]) as session:
                await runs.start_run(
                    session, people[Persona.MEERA], started.thread.id, RunCreate(message="Hi")
                )


# Cancel


async def test_cancelling_a_queued_run_ends_it_at_once(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test:
        run_id = await ask(test.sessions, priya)
        async with as_user(test.sessions, priya) as session:
            cancelled = await runs.cancel_run(session, priya, run_id)
        with pytest.raises(NotFound):
            await runs.execute_turn(test.deps, run_id)
        with pytest.raises(runs.RunFinished):
            async with as_user(test.sessions, priya) as session:
                await runs.cancel_run(session, priya, run_id)

    assert cancelled.status is RunStatus.CANCELLED
    assert types_of(company, run_id) == ["run.queued", "run.cancelled"]
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'agent_run.cancelled' "
        "AND entity_id = %s",
        (run_id,),
    ) == [(1,)]


async def test_cancelling_a_running_run_stops_it_at_its_next_sentence(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    hold, answering = asyncio.Event(), asyncio.Event()
    script = Script(writes=(), sentences=3, hold=hold, answering=answering)
    async with copilot_on(company, script=script) as test:
        run_id = await ask(test.sessions, priya)
        turn = asyncio.create_task(runs.execute_turn(test.deps, run_id))
        await asyncio.wait_for(answering.wait(), 30)
        async with as_user(test.sessions, priya) as session:
            asked = await runs.cancel_run(session, priya, run_id)
        assert asked.status is RunStatus.RUNNING
        hold.set()
        await turn

    assert status_of(company, run_id) is RunStatus.CANCELLED
    kinds = types_of(company, run_id)
    assert kinds[-1] == "run.cancelled"
    # The sentence under way when the flag was read back goes out; no other follows.
    assert kinds.count("answer.delta") == 1
    assert "run.completed" not in kinds


async def test_cancelling_a_waiting_run_cancels_its_proposals_and_their_approvals(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=Script(writes=[("request_leave", CASUAL)])) as test:
        run_id = await ask(test.sessions, priya)
        await runs.execute_turn(test.deps, run_id)
        async with as_user(test.sessions, priya) as session:
            cancelled = await runs.cancel_run(session, priya, run_id)

    assert cancelled.status is RunStatus.CANCELLED
    ((action_id, status),) = actions_of(company, run_id)
    assert status is ActionStatus.CANCELLED
    assert fetch_all(
        company.owner_url,
        "SELECT status FROM app.approvals WHERE subject_id = %s",
        (action_id,),
    ) == [("cancelled",)]
    assert types_of(company, run_id)[-1] == "run.cancelled"
    assert fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",)) == [(0,)]


async def test_someone_else_cannot_cancel_a_run_not_even_an_admin(company: Database) -> None:
    people = persona_principals(company.owner_url)
    async with copilot_on(company) as test:
        run_id = await ask(test.sessions, people[Persona.PRIYA])
        for persona in (Persona.MEERA, Persona.KABIR):
            with pytest.raises(NotFound):
                async with as_user(test.sessions, people[persona]) as session:
                    await runs.cancel_run(session, people[persona], run_id)

    assert status_of(company, run_id) is RunStatus.QUEUED


# Feedback


async def test_feedback_waits_for_the_end_and_replaces_the_earlier_one(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test:
        run_id = await ask(test.sessions, priya)
        with pytest.raises(runs.RunActive):
            async with as_user(test.sessions, priya) as session:
                await runs.give_feedback(
                    session, priya, run_id, RunFeedbackIn.model_validate({"rating": "up"})
                )
        await runs.execute_turn(test.deps, run_id)
        async with as_user(test.sessions, priya) as session:
            await runs.give_feedback(
                session, priya, run_id, RunFeedbackIn.model_validate({"rating": "up"})
            )
        async with as_user(test.sessions, priya) as session:
            again = await runs.give_feedback(
                session,
                priya,
                run_id,
                RunFeedbackIn.model_validate(
                    {"rating": "down", "tags": ["wrong"], "comment": "Not that week."}
                ),
            )

    assert (again.rating, again.tags, again.comment) == ("down", ["wrong"], "Not that week.")
    assert fetch_all(
        company.owner_url, "SELECT rating FROM ai.agent_feedback WHERE run_id = %s", (run_id,)
    ) == [("down",)]
    assert types_of(company, run_id)[-2:] == ["feedback.recorded", "feedback.recorded"]
