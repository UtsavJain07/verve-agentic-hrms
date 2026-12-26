"""Row-level security and privileges of the analytics questions and pins, by raw SQL.

The seeded company is copied once for this module, with a question and a pin each of Priya's,
Arjun's and Meera's added. Every statement runs in a transaction that is rolled back, and every
context takes turns on one pooled connection, so no context may leak into the next.
"""

import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text

from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import (
    CHANGED,
    REFUSED,
    UNCHANGED,
    attempt,
    persona_principals,
    user_context,
    visible_rows,
)
from testkit.talent import one_connection
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
ASKERS: Final = ("priya", "arjun", "meera")
ADDED: Final = {f"{who}_{kind}": uuid.uuid4() for who in ASKERS for kind in ("question", "pin")}
SHA256: Final = "a" * 64
QUESTION: Final = (
    "INSERT INTO ai.analytics_queries (id, created_at, user_id, channel, question, status, "
    "attempts, sql, row_count) VALUES (%(id)s, now(), %(user)s, 'ui', 'Headcount by department', "
    "'answered', 1, 'SELECT 1', 1)"
)
PIN: Final = (
    "INSERT INTO app.analytics_pins (id, created_at, updated_at, version, user_id, question, sql, "
    "sql_sha256, chart, title) VALUES (%(id)s, now(), now(), 1, %(user)s, 'Headcount', "
    '\'SELECT 1\', %(sha)s, \'{"type": "table", "title": "Headcount"}\', \'Headcount\')'
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    # The asker logs their own question, and the system anyone's.
    "log a question of Arjun's": (
        "INSERT INTO ai.analytics_queries (created_at, user_id, channel, question, status, "
        "attempts) VALUES (now(), :arjun_user, 'agent', 'Attrition', 'refused', 0)",
        "DDRDDR",
    ),
    # Nobody changes a logged question.
    "change Arjun's question": (
        "UPDATE ai.analytics_queries SET question = 'Changed' WHERE id = :arjun_question",
        "DDDDDD",
    ),
    # Only the system deletes questions (retention).
    "delete Arjun's question": (
        "DELETE FROM ai.analytics_queries WHERE id = :arjun_question",
        "NNNNNR",
    ),
    "pin for Arjun": (
        "INSERT INTO app.analytics_pins (created_at, updated_at, version, user_id, question, sql, "
        "sql_sha256, chart, title) VALUES (now(), now(), 1, :arjun_user, 'Leavers', 'SELECT 2', "
        "repeat('b', 64), '{}', 'Leavers')",
        "DDRDDR",
    ),
    "rename Arjun's pin": (
        "UPDATE app.analytics_pins SET title = 'Renamed' WHERE id = :arjun_pin",
        "NNRNNR",
    ),
    "unpin Arjun's pin": (
        "DELETE FROM app.analytics_pins WHERE id = :arjun_pin",
        "NNRNNR",
    ),
}


# (the columns after the question, their SQL values, the constraint that refuses them), stored as
# the owner. Postgres tests the checks in the order of their names, so each case breaks one only.
REFUSALS: Final = {
    "a refused question that was drafted": (
        "status, attempts",
        "'refused', 1",
        "ck_analytics_queries_refused",
    ),
    "a drafted question without an attempt": (
        "status, attempts",
        "'failed', 0",
        "ck_analytics_queries_refused",
    ),
    "a third attempt": ("status, attempts", "'failed', 3", "ck_analytics_queries_attempts"),
    "a first statement without its correction": (
        "status, attempts, first_sql",
        "'failed', 1, 'SELECT 1'",
        "ck_analytics_queries_corrected",
    ),
    "an answer without its rows": (
        "status, attempts, sql",
        "'answered', 1, 'SELECT 1'",
        "ck_analytics_queries_answered",
    ),
    "an unknown status": ("status, attempts", "'guessed', 1", "ck_analytics_queries_status"),
    "an unknown flag": (
        "status, attempts, flags",
        "'failed', 1, '{guessed}'",
        "ck_analytics_queries_flags",
    ),
    "a prompt without its version": (
        "status, attempts, prompt_id",
        "'failed', 1, 'analytics.sql'",
        "ck_analytics_queries_prompt",
    ),
    "a digest that is not hexadecimal SHA-256": (
        "status, attempts, request_sha256",
        "'failed', 1, repeat('Z', 64)",
        "ck_analytics_queries_request_sha256",
    ),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company.

    Attributes:
        database: The copy.
        ids: The ids the statements name, by name.
    """

    database: Database
    ids: Mapping[str, Any]


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with a question and a pin of each asker added."""
    copy = copy_database(admin_url, roles, company_template.name)
    people = persona_principals(copy.owner_url)
    users = {f"{who}_user": people[persona].user_id for who, persona in PERSONAS.items()}
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        for who in ASKERS:
            user = users[f"{who}_user"]
            conn.execute(QUESTION, {"id": ADDED[f"{who}_question"], "user": user})
            conn.execute(PIN, {"id": ADDED[f"{who}_pin"], "user": user, "sha": SHA256})
    yield Secured(copy, ADDED | users)
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {"nobody": None, "system": system_context("test")} | personas


async def seen_by_each(
    secured: Secured, contexts: dict[str, RequestContext | None], table: str, kind: str
) -> dict[str, set[str]]:
    added = {secured.ids[f"{who}_{kind}"]: who for who in ASKERS}
    query = text(f"SELECT id FROM {table} WHERE id = ANY(:added)")  # noqa: S608 - a fixed table
    seen: dict[str, set[str]] = {}
    async with one_connection(secured.database.app_url) as sessions:
        for who in WHO:
            async with sessions() as session:
                session.info[CONTEXT_KEY] = contexts[who]
                try:
                    rows = await session.scalars(query, {"added": list(added)})
                    seen[who] = {added[row_id] for row_id in rows}
                finally:
                    await session.rollback()
    return seen


async def test_questions_are_their_asker_s_and_hr_admins_and_the_system_read_all(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    seen = await seen_by_each(secured, contexts, "ai.analytics_queries", "question")

    everyone = set(ASKERS)
    assert seen == {
        "nobody": set(),
        "priya": {"priya"},
        "arjun": {"arjun"},
        "meera": everyone,
        "kabir": everyone,
        "system": everyone,
    }


async def test_pins_are_their_owner_s_alone(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    seen = await seen_by_each(secured, contexts, "app.analytics_pins", "pin")

    assert seen == {
        "nobody": set(),
        "priya": {"priya"},
        "arjun": {"arjun"},
        "meera": {"meera"},
        "kabir": set(),
        "system": set(ASKERS),
    }


async def test_without_a_context_nothing_is_visible(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    async with one_connection(secured.database.app_url) as sessions:
        counted = {
            table: await visible_rows(sessions, contexts["nobody"], table)
            for table in ("ai.analytics_queries", "app.analytics_pins")
        }

    assert counted == {"ai.analytics_queries": 0, "app.analytics_pins": 0}


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_what_its_policy_allows(
    secured: Secured, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.database.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


@pytest.mark.parametrize("case", list(REFUSALS))
def test_the_constraints_refuse_an_inconsistent_question(secured: Secured, case: str) -> None:
    columns, values, constraint = REFUSALS[case]
    statement = (
        "INSERT INTO ai.analytics_queries (created_at, user_id, channel, question, "  # noqa: S608
        f"{columns}) VALUES (now(), %(arjun_user)s, 'ui', 'Headcount', {values})"
    )

    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        with pytest.raises(psycopg.errors.CheckViolation) as refused:
            conn.execute(statement, secured.ids)
        conn.rollback()

    assert refused.value.diag.constraint_name == constraint


def test_a_person_pins_a_statement_once(secured: Secured) -> None:
    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                PIN, {"id": uuid.uuid4(), "user": secured.ids["arjun_user"], "sha": SHA256}
            )
        conn.rollback()
