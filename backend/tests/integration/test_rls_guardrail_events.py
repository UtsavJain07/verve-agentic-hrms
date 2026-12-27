"""Row-level security and constraints of the guardrail events, `ai.guardrail_events`, by raw SQL.

The seeded company is copied once for this module, with three events added: a flag on Priya's
message in Vera, an MCP tool refused to Arjun's token, and a question flagged in analytics with
no person named. Every statement runs in a transaction that is rolled back, and every context
takes turns on one pooled connection, so no context may leak into the next. The last tests record
an event through `record_guardrail_event` in a person's own context, commit it and remove it again.
"""

import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.event import listen
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import (
    CHANGED,
    REFUSED,
    UNCHANGED,
    attempt,
    persona_principals,
    sessions_on,
    user_context,
    visible_rows,
)
from testkit.talent import one_connection
from verve.ai.guardrails.events import record_guardrail_event
from verve.ai.guardrails.schemas import GuardrailChannel, GuardrailEventCreate, GuardrailSource
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url, transaction
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

TABLE: Final = "ai.guardrail_events"
# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "pune_employee", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
ADDED: Final = {name: uuid.uuid4() for name in ("chat_flag", "tool_refused", "question")}
COLUMNS: Final = (
    'INSERT INTO ai.guardrail_events (id, at, channel, "check", action, source, score, detail, '
    "user_id, run_id, mcp_call_id, token_id, request_id) VALUES "
)
# One event of each kind, so every column takes a value somewhere.
ROWS: Final = COLUMNS + (
    "(%(chat_flag)s, now(), 'chat', 'input', 'flag', 'model', 0.9990, 'guard model 0.999', "
    "%(priya_user)s, %(run)s, NULL, NULL, NULL), "
    "(%(tool_refused)s, now(), 'mcp', 'tool_scope', 'block', 'rules', NULL, "
    "'tool outside the token scopes', %(arjun_user)s, NULL, %(call)s, %(token)s, %(request)s), "
    "(%(question)s, now(), 'analytics', 'input', 'flag', 'heuristics', NULL, "
    "'asks to skip the approval', NULL, NULL, NULL, NULL, NULL)"
)
PRIYAS_FLAG: Final = (
    COLUMNS + "(DEFAULT, now(), 'chat', 'input', 'flag', 'heuristics', NULL, 'asks to skip the "
    "approval', :priya_user, :run, NULL, NULL, NULL)"
)
NOBODYS_FLAG: Final = (
    COLUMNS + "(DEFAULT, now(), 'analytics', 'input', 'block', 'heuristics', NULL, 'asks for "
    "the instructions', NULL, NULL, NULL, NULL, NULL)"
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    # The person a flag concerns writes it in their own transaction; the system writes any.
    "add an event about Priya": (PRIYAS_FLAG, "DRDDDDR"),
    "add an event about nobody": (NOBODYS_FLAG, "DDDDDDR"),
    # Nobody rewrites an event, not even the system.
    "change an event": (
        "UPDATE ai.guardrail_events SET detail = 'rewritten' WHERE id = :chat_flag",
        "DDDDDDD",
    ),
    # Only the prune of old rows deletes them.
    "delete an event": ("DELETE FROM ai.guardrail_events WHERE id = :chat_flag", "NNNNNNR"),
}

GOOD: Final[Mapping[str, Any]] = {
    "channel": "mcp",
    "check": "tool_scope",
    "action": "block",
    "source": "rules",
    "score": None,
    "detail": "tool outside the token scopes",
    "request_id": None,
}
REFUSAL: Final = (
    'INSERT INTO ai.guardrail_events (at, channel, "check", action, source, score, detail, '
    "request_id) VALUES (now(), %(channel)s, %(check)s, %(action)s, %(source)s, %(score)s, "
    "%(detail)s, %(request_id)s)"
)
REFUSALS: Final = {
    "an unknown channel": ({"channel": "email"}, "ck_guardrail_events_channel"),
    "an unknown check": ({"check": "spelling"}, "ck_guardrail_events_check"),
    "an unknown action": ({"action": "shrug"}, "ck_guardrail_events_action"),
    "an unknown source": ({"source": "hunch"}, "ck_guardrail_events_source"),
    "a score above 1": ({"score": 1.5}, "ck_guardrail_events_score"),
    "a negative score": ({"score": -0.1}, "ck_guardrail_events_score"),
    "a detail too long": ({"detail": "x" * 301}, "ck_guardrail_events_detail"),
    "an empty request id": ({"request_id": ""}, "ck_guardrail_events_request_id"),
    "a request id too long": ({"request_id": "r" * 65}, "ck_guardrail_events_request_id"),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company.

    Attributes:
        database: The copy.
        ids: The ids the statements name, by name.
        pune_employee: An employee of the Pune office.
    """

    database: Database
    ids: Mapping[str, Any]
    pune_employee: Principal


def pune_employee(owner_url: str) -> Principal:
    """Return an active employee (not a manager) of the Pune office."""
    ((user_id, employee_id),) = fetch_all(
        owner_url,
        "SELECT u.id, u.employee_id FROM app.users u "
        "JOIN app.employees e ON e.id = u.employee_id "
        "JOIN app.locations l ON l.id = e.location_id "
        "WHERE l.city = 'Pune' AND u.role = 'employee' AND e.status = 'active' "
        "ORDER BY u.email LIMIT 1",
    )
    return Principal(user_id, employee_id, Role.EMPLOYEE)


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with the events of `ROWS` added."""
    copy = copy_database(admin_url, roles, company_template.name)
    people = persona_principals(copy.owner_url)
    ids = ADDED | {
        "run": uuid.uuid4(),
        "call": uuid.uuid4(),
        "token": uuid.uuid4(),
        "request": "a" * 32,
        "priya_user": people[Persona.PRIYA].user_id,
        "arjun_user": people[Persona.ARJUN].user_id,
    }
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        conn.execute(ROWS, ids)
    yield Secured(copy, ids, pune_employee(copy.owner_url))
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {
        "nobody": None,
        "pune_employee": user_context(secured.pune_employee),
        "system": system_context("test"),
    } | personas


async def test_hr_admins_and_the_system_read_every_event_and_nobody_else_any(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    async with one_connection(secured.database.app_url) as sessions:
        seen = {who: await visible_rows(sessions, contexts[who], TABLE) for who in WHO}

    total = len(ADDED)
    assert seen == {
        "nobody": 0,
        "priya": 0,
        "pune_employee": 0,
        "arjun": 0,
        "meera": total,
        "kabir": total,
        "system": total,
    }


@pytest.mark.parametrize("change", list(WRITES))
async def test_events_are_written_by_their_person_or_the_system_and_never_changed(
    secured: Secured, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.database.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


@pytest.mark.parametrize("refusal", list(REFUSALS))
def test_an_event_that_breaks_a_rule_is_refused(secured: Secured, refusal: str) -> None:
    changes, constraint = REFUSALS[refusal]
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.CheckViolation) as refused,
    ):
        conn.execute(REFUSAL, {**GOOD, **changes})

    assert refused.value.diag.constraint_name == constraint


def test_the_good_event_the_refusals_start_from_is_accepted(secured: Secured) -> None:
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        conn.execute(REFUSAL, GOOD)
        conn.rollback()


def test_an_event_names_a_real_user(secured: Secured) -> None:
    statement = (
        'INSERT INTO ai.guardrail_events (at, channel, "check", action, source, detail, user_id) '
        "VALUES (now(), 'chat', 'input', 'flag', 'heuristics', 'flagged', %(user)s)"
    )
    with (
        psycopg.connect(libpq_url(secured.database.owner_url)) as conn,
        pytest.raises(psycopg.errors.ForeignKeyViolation) as refused,
    ):
        conn.execute(statement, {"user": uuid.uuid4()})

    assert refused.value.diag.constraint_name == "fk_guardrail_events_user_id_users"


async def seen_by(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext | None, detail: str
) -> int:
    """Count the events with `detail` that `context` sees."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            query = text("SELECT count(*) FROM ai.guardrail_events WHERE detail = :detail")
            count: int = (await session.execute(query, {"detail": detail})).scalar_one()
        finally:
            await session.rollback()
    return count


@pytest.mark.parametrize("who", ["priya", "arjun"])
async def test_a_person_records_an_event_in_their_own_context_without_reading_it_back(
    secured: Secured, contexts: dict[str, RequestContext | None], who: str
) -> None:
    # An insert that returned the new row would need the read policy, which only HR, admins and
    # the system pass: the event must go in with a plain INSERT.
    context = contexts[who]
    assert context is not None
    assert context.user_id is not None
    detail = f"recorded in the context of {who}"
    event = GuardrailEventCreate(
        channel=GuardrailChannel.MCP,
        check=GuardCheck.TOOL_SCOPE,
        action=GuardAction.BLOCK,
        source=GuardrailSource.RULES,
        detail=detail,
        user_id=context.user_id,
        request_id="c" * 32,
    )
    inserts: list[str] = []

    def keep(*args: Any) -> None:
        statement = str(args[2])
        if statement.startswith("INSERT INTO ai.guardrail_events"):
            inserts.append(statement)

    try:
        async with sessions_on(secured.database.app_url) as sessions:
            listen(sessions.kw["bind"].sync_engine, "before_cursor_execute", keep)
            async with transaction(sessions, context) as session:
                await record_guardrail_event(session, event)
            seen = (await seen_by(sessions, context, detail), await seen_by(sessions, None, detail))
            by_system = await seen_by(sessions, contexts["system"], detail)
    finally:
        with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
            conn.execute("DELETE FROM ai.guardrail_events WHERE detail = %s", (detail,))

    assert len(inserts) == 1
    assert "RETURNING" not in inserts[0].upper()
    assert (seen, by_system) == ((0, 0), 1)
    stored = fetch_all(
        secured.database.owner_url,
        "SELECT count(*) FROM ai.guardrail_events WHERE detail = %s",
        (detail,),
    )
    assert stored == [(0,)]  # removed again, so the other tests' counts hold


def test_the_app_role_may_add_read_and_delete_but_never_update(secured: Secured) -> None:
    (row,) = fetch_all(
        secured.database.admin_url,
        "SELECT has_table_privilege('verve_app', %s, 'INSERT'), "
        "has_table_privilege('verve_app', %s, 'SELECT'), "
        "has_table_privilege('verve_app', %s, 'DELETE'), "
        "has_table_privilege('verve_app', %s, 'UPDATE')",
        (TABLE, TABLE, TABLE, TABLE),
    )

    assert row == (True, True, True, False)
