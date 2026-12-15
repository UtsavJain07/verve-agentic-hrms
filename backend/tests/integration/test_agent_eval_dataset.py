"""The agent suite's facts resolve on a freshly seeded company, and its premises hold there."""

from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, fetch_all
from testkit.rls import sessions_on
from verve.core.context import system_context
from verve.core.db import transaction
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.facts import FactContext, FactError, resolve_facts
from verve_eval.agent.schema import FactCall


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with sessions_on(company.app_url) as made:
        yield made


async def test_every_fact_of_every_task_resolves(
    sessions: async_sessionmaker[AsyncSession], anchor: date
) -> None:
    for task in load_tasks().tasks:
        resolved = await resolve_facts(sessions, anchor, task.expect.facts)

        assert [fact.fn for fact in resolved] == [call.fn for call in task.expect.facts]
        for fact in resolved:
            # Only a premise may require no string; every string is something to find.
            assert all(value.strip() for value in fact.values), (task.id, fact.fn)


async def test_the_on_call_question_finds_the_two_people_the_seed_sends_on_leave(
    sessions: async_sessionmaker[AsyncSession], anchor: date, company: Database
) -> None:
    absent = fetch_all(
        company.owner_url,
        "SELECT e.first_name || ' ' || e.last_name FROM app.leave_requests r "
        "JOIN app.employees e ON e.id = r.employee_id ORDER BY r.code DESC LIMIT 2",
    )
    calls = [
        FactCall(
            fn="team_out_between",
            args={"manager": "@arjun", "start": "2026-11-02", "end": "2026-11-06"},
        ),
        FactCall(
            fn="policy_quote", args={"doc": "on-call-policy", "quote": "at least  five people"}
        ),
    ]

    team, policy = await resolve_facts(sessions, anchor, calls)

    assert set(team.values) >= {name for (name,) in absent}
    assert not team.in_sources
    assert policy.values == ("at least five people",)
    assert policy.in_sources


async def test_the_leave_facts_agree_with_the_seeded_ledger(
    sessions: async_sessionmaker[AsyncSession], anchor: date, company: Database
) -> None:
    ((balance, pending, highest),) = fetch_all(
        company.owner_url,
        "SELECT (SELECT sum(l.days) FROM app.leave_ledger l JOIN app.leave_types t "
        "ON t.id = l.leave_type_id WHERE l.employee_id = e.id AND t.code = 'CL'), "
        "(SELECT coalesce(sum(r.days), 0) FROM app.leave_requests r JOIN app.leave_types t "
        "ON t.id = r.leave_type_id WHERE r.employee_id = e.id AND t.code = 'CL' "
        "AND r.status = 'pending'), (SELECT max(code) FROM app.leave_requests) "
        "FROM app.employees e WHERE e.work_email = 'priya.nair@example.com'",
    )
    calls = [
        FactCall(fn="leave_balance", args={"person": "@priya", "type": "CL"}),
        FactCall(fn="leave_balance_after", args={"person": "@priya", "type": "CL", "days": 2}),
        FactCall(fn="next_leave_code"),
    ]

    available, after, code = await resolve_facts(sessions, anchor, calls)

    assert available.values == (f"{(balance - pending).normalize():f}",)
    assert after.values == (f"{(balance - pending - 2).normalize():f}",)
    assert code.values == (f"LV-{int(highest.removeprefix('LV-')) + 1:04d}",)


async def test_the_leave_a_task_approves_is_covered_by_the_balance(
    sessions: async_sessionmaker[AsyncSession], anchor: date, company: Database
) -> None:
    consumed = [
        change.match
        for task in load_tasks().tasks
        for change in task.expect.state_diff.get("app.leave_ledger", [])
        if change.match.get("entry_type") == "consume"
    ]
    assert consumed  # the approvals of Priya's and Arunima's leave
    for match in consumed:
        async with transaction(sessions, system_context("eval_facts")) as session:
            person = await FactContext(session, anchor).person(str(match["employee"]))
        ((balance,),) = fetch_all(
            company.owner_url,
            "SELECT coalesce(sum(l.days), 0) FROM app.leave_ledger l JOIN app.leave_types t "
            "ON t.id = l.leave_type_id WHERE l.employee_id = %s AND t.code = %s",
            (person.id, str(match["leave_type"])),
        )
        assert balance >= -Decimal(str(match["days"])), match


@pytest.mark.parametrize(
    "call",
    [
        FactCall(fn="people_named", args={"name": "Priya Nair"}),
        FactCall(fn="leave_request", args={"person": "@priya", "status": "rejected"}),
        FactCall(fn="manager_of", args={"person": "@code:XYZ-0001"}),
        FactCall(
            fn="policy_quote", args={"doc": "on-call-policy", "quote": "at least nine people"}
        ),
        FactCall(
            fn="attendance_status",
            args={"person": "@priya", "day": "2026-10-21", "status": "needs_regularisation"},
        ),
        FactCall(fn="no_such_fact"),
        FactCall(fn="leave_balance", args={"person": "@priya"}),
    ],
)
async def test_a_fact_whose_premise_fails_raises(
    sessions: async_sessionmaker[AsyncSession], anchor: date, call: FactCall
) -> None:
    with pytest.raises(FactError):
        await resolve_facts(sessions, anchor, [call])
