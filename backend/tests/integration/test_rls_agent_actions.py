"""Row-level security of the assistant's proposed actions and their approvals.

A copy of the seeded company gets Priya's leave proposal through the app, waiting for them. Then
raw SQL as the app role, for nobody, Priya, a Pune employee, Arjun (their manager), Meera (HR),
Kabir (admin) and the system in turn on one pooled connection: the action is seen by Priya, admins
and the system; its approval by Priya and the system only, while HR and admins still see every
business approval; the app role may change only an action's decision and execution columns, and
only its asker or the system may; nobody but the system deletes one or changes an approval.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.copilot_runs import CASUAL, Script, actions_of, ask, copilot_on
from testkit.databases import Database, fetch_all
from testkit.rls import CHANGED, REFUSED, UNCHANGED, attempt, persona_principals, user_context
from testkit.talent import one_connection
from verve.ai.copilot import runs
from verve.core.context import RequestContext, system_context
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

WHO: Final = ("nobody", "priya", "pune_employee", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,
    "arjun": Persona.ARJUN,
    "meera": Persona.MEERA,
    "kabir": Persona.KABIR,
}
ACTIONS: Final = "SELECT count(*) FROM ai.agent_actions"
PROPOSALS: Final = "SELECT count(*) FROM app.approvals WHERE kind = 'agent_action'"
BUSINESS: Final = "SELECT count(*) FROM app.approvals WHERE kind = 'business'"
BUSINESS_OF: Final = (
    "SELECT count(*) FROM app.approvals WHERE kind = 'business' "
    "AND (requested_by = %(me)s OR approver_id = %(me)s)"
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges refused it.
WRITES: Final = {
    # A granted column (a decision sets it): changed only by the asker and the system.
    "touch an action": (
        "UPDATE ai.agent_actions SET version = version + 1 WHERE id = :action",
        "NRNNNNR",
    ),
    "change an action's tool": (
        "UPDATE ai.agent_actions SET tool = 'cancel_leave_request' WHERE id = :action",
        "D" * 7,
    ),
    "change an action's arguments": (
        "UPDATE ai.agent_actions SET args = '{}'::jsonb WHERE id = :action",
        "D" * 7,
    ),
    "change an action's run": (
        "UPDATE ai.agent_actions SET run_id = run_id WHERE id = :action",
        "D" * 7,
    ),
    "delete an action": ("DELETE FROM ai.agent_actions WHERE id = :action", "NNNNNNR"),
    # Approvals are written by the system alone (the approvals service decides as the system).
    "touch a proposal's approval": (
        "UPDATE app.approvals SET version = version + 1 WHERE id = :approval",
        "NNNNNNR",
    ),
}


@dataclass(frozen=True, slots=True)
class Seeded:
    """Priya's proposal, and who acts.

    Attributes:
        ids: The action and its approval.
        contexts: Each actor's request context (`None` for nobody).
        employees: Each person's employee record.
    """

    ids: Mapping[str, uuid.UUID]
    contexts: Mapping[str, RequestContext | None]
    employees: Mapping[str, uuid.UUID | None]


async def test_a_proposal_is_seen_by_its_asker_admins_and_the_system(company: Database) -> None:
    seeded = await seed(company)
    async with one_connection(company.app_url) as sessions:
        seen = {who: await count(sessions, seeded.contexts[who], ACTIONS) for who in WHO}

    assert seen == {
        "nobody": 0,
        "priya": 1,
        "pune_employee": 0,
        "arjun": 0,
        "meera": 0,
        "kabir": 1,
        "system": 1,
    }


async def test_hr_and_admins_see_every_business_approval_and_no_ones_proposal(
    company: Database,
) -> None:
    seeded = await seed(company)
    async with one_connection(company.app_url) as sessions:
        proposals = {who: await count(sessions, seeded.contexts[who], PROPOSALS) for who in WHO}
        business = {who: await count(sessions, seeded.contexts[who], BUSINESS) for who in WHO}

    assert proposals == {
        "nobody": 0,
        "priya": 1,
        "pune_employee": 0,
        "arjun": 0,
        "meera": 0,
        "kabir": 0,
        "system": 1,
    }
    ((every,),) = fetch_all(company.owner_url, BUSINESS, ())
    assert every > 0
    for who in ("priya", "pune_employee", "arjun"):
        ((theirs,),) = fetch_all(company.owner_url, BUSINESS_OF, {"me": seeded.employees[who]})
        assert business[who] == theirs, who
    assert business["arjun"] > 0
    assert (business["meera"], business["kabir"], business["system"]) == (every, every, every)
    assert business["nobody"] == 0


@pytest.mark.parametrize("change", list(WRITES))
async def test_only_the_asker_and_the_system_change_a_proposal_and_only_its_decision(
    company: Database, change: str
) -> None:
    seeded = await seed(company)
    statement, expected = WRITES[change]
    async with one_connection(company.app_url) as sessions:
        outcomes = [
            await attempt(sessions, seeded.contexts[who], statement, seeded.ids) for who in WHO
        ]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


async def seed(company: Database) -> Seeded:
    """Leave Priya's leave proposal waiting for them, through the app."""
    people = persona_principals(company.owner_url)
    priya = people[Persona.PRIYA]
    async with copilot_on(company, script=Script(writes=[("request_leave", CASUAL)])) as test:
        run_id = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
        await runs.execute_turn(test.deps, run_id)
    ((action_id, _),) = actions_of(company, run_id)
    ((approval_id,),) = fetch_all(
        company.owner_url,
        "SELECT approval_id FROM ai.agent_actions WHERE id = %s",
        (action_id,),
    )
    actors = {who: people[persona] for who, persona in PERSONAS.items()}
    actors["pune_employee"] = pune_employee(company)
    contexts: dict[str, RequestContext | None] = {
        who: user_context(principal) for who, principal in actors.items()
    }
    return Seeded(
        ids={"action": action_id, "approval": approval_id},
        contexts=contexts | {"nobody": None, "system": system_context("test")},
        employees={who: principal.employee_id for who, principal in actors.items()},
    )


async def count(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext | None, query: str
) -> int:
    """Run a count for `context`, in a transaction rolled back."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            seen: int = (await session.execute(text(query))).scalar_one()
        finally:
            await session.rollback()
    return seen


def pune_employee(company: Database) -> Principal:
    """Return an active employee (not a manager) of the Pune office."""
    ((user_id, employee_id),) = fetch_all(
        company.owner_url,
        "SELECT u.id, u.employee_id FROM app.users u "
        "JOIN app.employees e ON e.id = u.employee_id "
        "JOIN app.locations l ON l.id = e.location_id "
        "WHERE l.city = 'Pune' AND u.role = 'employee' AND e.status = 'active' "
        "ORDER BY u.email LIMIT 1",
    )
    return Principal(user_id, employee_id, Role.EMPLOYEE)
