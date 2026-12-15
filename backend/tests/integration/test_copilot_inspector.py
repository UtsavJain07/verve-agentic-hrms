"""The Inspector's view of a run: its steps with their calls and tools, checkpoints, feedback.

The asker sees everything; an admin sees the same run with pay details hidden (the payroll tools'
results and arguments); anyone else gets 404. The checkpoints listed are the runtime's, the same
the store lists.
"""

from typing import Final

import pytest

from testkit.copilot import J7_MESSAGE
from testkit.copilot_runs import Script, as_user, ask, copilot_on
from testkit.databases import Database
from testkit.rls import persona_principals
from verve.ai.copilot import inspector, runs
from verve.ai.copilot.events import HIDDEN_PAY
from verve.ai.copilot.graph import GRAPH
from verve.ai.copilot.models import FeedbackRating
from verve.ai.copilot.schemas import RunFeedbackIn
from verve.core.errors import NotFound
from verve.modules.identity.schemas import Persona

READS: Final = Script(reads=[("get_leave_balances", {}), ("list_my_payslips", {})])
STEPS: Final = ["load_context", "specialist", "respond_direct", "verify"]


async def test_a_run_reads_as_its_steps_tools_checkpoints_and_feedback(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=READS) as test:
        run_id = await ask(test.sessions, priya, "My balances and payslips")
        await runs.execute_turn(test.deps, run_id)
        async with as_user(test.sessions, priya) as session:
            before = await inspector.run_detail(session, priya, run_id, deps=test.deps)
            await runs.give_feedback(
                session, priya, run_id, RunFeedbackIn(rating=FeedbackRating.UP)
            )
        async with as_user(test.sessions, priya) as session:
            after = await inspector.run_detail(session, priya, run_id, deps=test.deps)
        stored = await test.deps.store.history(run_id)

    assert [step.node for step in before.steps] == STEPS
    assert all(step.ended_seq is not None and step.ms is not None for step in before.steps)
    first = before.steps[1]
    assert not before.steps[0].tools
    assert [(tool.call_id, tool.tool, tool.ok) for tool in first.tools] == [
        ("c1", "get_leave_balances", True),
        ("c2", "list_my_payslips", True),
    ]
    assert HIDDEN_PAY not in {tool.summary for tool in first.tools}
    assert [view.node for view in before.checkpoints] == ["input", *STEPS]
    assert [(view.id, view.node) for view in stored] == [
        (view.id, view.node) for view in before.checkpoints
    ]
    assert before.message == "My balances and payslips"
    assert before.feedback is None
    assert after.feedback is not None
    assert after.feedback.rating is FeedbackRating.UP


async def test_an_admin_sees_the_run_with_pay_hidden_and_no_one_else_sees_it(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    async with copilot_on(company, script=READS) as test:
        run_id = await ask(test.sessions, priya, "My balances and payslips")
        await runs.execute_turn(test.deps, run_id)
        async with as_user(test.sessions, priya) as session:
            own = await inspector.run_detail(session, priya, run_id, deps=test.deps)
        async with as_user(test.sessions, kabir) as session:
            admin = await inspector.run_detail(session, kabir, run_id, deps=test.deps)
        for persona in (Persona.ARJUN, Persona.MEERA):
            with pytest.raises(NotFound):
                async with as_user(test.sessions, people[persona]) as session:
                    await inspector.run_detail(session, people[persona], run_id)

    balances, payslips = admin.steps[1].tools
    assert balances.summary == own.steps[1].tools[0].summary
    assert payslips.summary == HIDDEN_PAY
    assert own.steps[1].tools[1].summary != HIDDEN_PAY
    assert [step.node for step in admin.steps] == [step.node for step in own.steps]
    assert admin.checkpoints == own.checkpoints


async def test_a_graph_run_shows_its_model_calls_and_its_waiting_proposal(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    async with copilot_on(company, graph=GRAPH) as test:
        run_id = await ask(test.sessions, priya, J7_MESSAGE)
        await runs.execute_turn(test.deps, run_id)
        async with as_user(test.sessions, priya) as session:
            detail = await inspector.run_detail(session, priya, run_id, deps=test.deps)
        async with as_user(test.sessions, kabir) as session:
            admin = await inspector.run_detail(session, kabir, run_id, deps=test.deps)

    nodes = [
        step.node if step.task_id is None else f"{step.node}:{step.task_id}"
        for step in detail.steps
    ]
    assert nodes == [
        "load_context",
        "guard_in",
        "route",
        "specialist:t1",
        "synthesize",
        "verify",
        "stage_proposals",
        "approval_gate",
    ]
    by_node = {step.node: step for step in detail.steps}
    assert [call.purpose for call in by_node["route"].calls] == ["route"]
    assert all(call.tokens_in > 0 for step in detail.steps for call in step.calls)
    assert "request_leave" in {tool.tool for tool in by_node["specialist"].tools}
    assert by_node["approval_gate"].ended_seq is not None
    (card,) = detail.actions
    assert card.tool == "request_leave"
    assert admin.actions == detail.actions
    assert detail.checkpoints[-1].next == ["approval_gate"]
