"""Row-level security of the assistant's conversations, runs, messages, events and feedback.

A copy of the seeded company gets three conversations through the app: Priya's leave proposal
waiting for them, Arjun's answered question with their feedback, and Kabir's answered question.
Then raw SQL as the app role, for nobody, Priya, a Pune employee, Arjun, Meera, Kabir and the
system in turn on one pooled connection: each sees their own rows, HR every person's feedback,
admins and the system everything, and nobody nothing. Events and messages are never changed by
anyone; a run is changed only by its asker and the system.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, LiteralString

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.copilot_runs import CASUAL, Script, as_user, ask, copilot_on
from testkit.databases import Database, fetch_all
from testkit.rls import CHANGED, REFUSED, UNCHANGED, attempt, persona_principals, user_context
from testkit.talent import one_connection
from verve.ai.copilot import runs
from verve.ai.copilot.models import FeedbackRating
from verve.ai.copilot.schemas import RunFeedbackIn
from verve.core.context import RequestContext, system_context
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "pune_employee", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee
    "arjun": Persona.ARJUN,  # manager, Priya's
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
# Each table, with its rows counted per person as the owner (every row names its person).
OWNER_COUNTS: Final[Mapping[str, LiteralString]] = {
    "ai.agent_threads": "SELECT user_id, count(*) FROM ai.agent_threads GROUP BY user_id",
    "ai.agent_runs": "SELECT user_id, count(*) FROM ai.agent_runs GROUP BY user_id",
    "ai.agent_messages": "SELECT user_id, count(*) FROM ai.agent_messages GROUP BY user_id",
    "ai.agent_events": "SELECT user_id, count(*) FROM ai.agent_events GROUP BY user_id",
    "ai.agent_feedback": "SELECT user_id, count(*) FROM ai.agent_feedback GROUP BY user_id",
}
# Who sees every row of a table, beyond its own: by role.
SEES_ALL: Final = {
    "ai.agent_threads": {"kabir", "system"},
    "ai.agent_runs": {"kabir", "system"},
    "ai.agent_messages": {"kabir", "system"},
    "ai.agent_events": {"kabir", "system"},
    "ai.agent_feedback": {"meera", "kabir", "system"},
}

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges refused it.
WRITES: Final = {
    "rewrite an event": (
        "UPDATE ai.agent_events SET data = data WHERE run_id = :priya_run",
        "D" * 7,
    ),
    "rewrite a message": (
        "UPDATE ai.agent_messages SET content = content WHERE run_id = :arjun_run",
        "D" * 7,
    ),
    "delete an event": ("DELETE FROM ai.agent_events WHERE run_id = :priya_run", "NNNNNNR"),
    "ask a run to stop": (
        "UPDATE ai.agent_runs SET cancel_requested = true WHERE id = :priya_run",
        "NRNNNNR",
    ),
    "rename a conversation": (
        "UPDATE ai.agent_threads SET title = 'Renamed' WHERE id = :priya_thread",
        "NRNNNNR",
    ),
    "delete a run": ("DELETE FROM ai.agent_runs WHERE id = :arjun_run", "NNNNNNR"),
    "change feedback": (
        "UPDATE ai.agent_feedback SET comment = 'Changed' WHERE run_id = :arjun_run",
        "NNNRNNN",
    ),
    "delete feedback": ("DELETE FROM ai.agent_feedback WHERE run_id = :arjun_run", "NNNNNNR"),
}


@dataclass(frozen=True, slots=True)
class Seeded:
    """What the test's conversations left, and who acts.

    Attributes:
        ids: The rows the statements name.
        contexts: Each actor's request context (`None` for nobody).
        users: Each actor's user id, for the ones that are people.
    """

    ids: Mapping[str, uuid.UUID]
    contexts: Mapping[str, RequestContext | None]
    users: Mapping[str, uuid.UUID]


async def test_each_reads_their_own_rows_hr_all_feedback_and_admins_everything(
    company: Database,
) -> None:
    seeded = await seed(company)
    async with one_connection(company.app_url) as sessions:
        seen = {
            table: {who: await count(sessions, seeded.contexts[who], table) for who in WHO}
            for table in OWNER_COUNTS
        }

    for table in OWNER_COUNTS:
        by_person = owned(company, table)
        total = sum(by_person.values())
        expected = {
            who: total if who in SEES_ALL[table] else by_person.get(seeded.users.get(who), 0)
            for who in WHO
        }
        assert expected["nobody"] == 0
        assert seen[table] == expected, table
        assert total > expected["arjun"] > 0 or table == "ai.agent_feedback"
    assert seen["ai.agent_feedback"]["arjun"] == 1


@pytest.mark.parametrize("change", list(WRITES))
async def test_events_and_messages_are_never_changed_and_runs_only_by_their_askers(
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
    """Leave the three conversations behind, through the app."""
    people = persona_principals(company.owner_url)
    priya, arjun, kabir = people[Persona.PRIYA], people[Persona.ARJUN], people[Persona.KABIR]
    async with copilot_on(company, script=Script(writes=[("request_leave", CASUAL)])) as test:
        priya_run = await ask(test.sessions, priya, "Casual leave on Thursday and Friday")
        await runs.execute_turn(test.deps, priya_run)
    async with copilot_on(company) as test:
        arjun_run = await ask(test.sessions, arjun, "Hello")
        await runs.execute_turn(test.deps, arjun_run)
        async with as_user(test.sessions, arjun) as session:
            await runs.give_feedback(
                session, arjun, arjun_run, RunFeedbackIn(rating=FeedbackRating.DOWN)
            )
        kabir_run = await ask(test.sessions, kabir, "Hello")
        await runs.execute_turn(test.deps, kabir_run)
    ((priya_thread,),) = fetch_all(
        company.owner_url, "SELECT thread_id FROM ai.agent_runs WHERE id = %s", (priya_run,)
    )
    pune = pune_employee(company)
    actors = {who: people[persona] for who, persona in PERSONAS.items()} | {"pune_employee": pune}
    contexts: dict[str, RequestContext | None] = {
        who: user_context(principal) for who, principal in actors.items()
    }
    return Seeded(
        ids={"priya_run": priya_run, "arjun_run": arjun_run, "priya_thread": priya_thread},
        contexts=contexts | {"nobody": None, "system": system_context("test")},
        users={who: principal.user_id for who, principal in actors.items()},
    )


async def count(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext | None, table: str
) -> int:
    """Count the rows of `table` that `context` sees, in a transaction rolled back."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            query = text(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed names
            seen: int = (await session.execute(query)).scalar_one()
        finally:
            await session.rollback()
    return seen


def owned(company: Database, table: str) -> dict[uuid.UUID, int]:
    """Count a table's rows per person, as the owner."""
    rows = fetch_all(company.owner_url, OWNER_COUNTS[table], ())
    return {uuid.UUID(str(user)): int(found) for user, found in rows}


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
