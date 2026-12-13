"""The stage guard: the database refuses every stage move the pipeline does not allow.

Moves run by raw SQL as the app role in a system context, which row-level security lets change
every application, so only the trigger and the CHECKs decide. The seeded company is copied once
for this module, with an application at every stage, and at each closed stage once for every stage
it may have been closed from. Every move runs in a transaction that is rolled back.
"""

from collections.abc import Iterator
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.people import someone
from testkit.recruiting import (
    CLOSED_STAGES,
    OPEN_STAGES,
    STAGES,
    add_application,
    add_candidate,
    add_requisition,
)
from testkit.rls import persona_principals, sqlstate
from testkit.talent import one_connection
from verve.core.context import system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.modules.identity.schemas import Persona

STAGE_REFUSED: Final = "VR002"
CHECK_VIOLATION: Final = "23514"
MOVED: Final = "moved"
# The trigger's transition table, from the rows to the columns in the order of STAGES: `+` the
# move goes through, `x` it is refused, `=` is no move, and `r` goes through only back to the
# stage the application was closed from. Roles, reasons and offers are the service's rules: here
# offer -> hired goes through, which only the hire does.
TABLE: Final = {
    "applied": "=+xxx++",
    "screening": "+=+xx++",
    "interview": "x+=+x++",
    "offer": "xx+=+++",
    "hired": "xxxx=xx",
    "rejected": "rrrrx=x",
    "withdrawn": "rrrrxx=",
}
# Each application to move: its stage and, for a closed one, the stage it was closed from.
SOURCES: Final = [(stage, None) for stage in (*OPEN_STAGES, "hired")] + [
    (stage, closed_from) for stage in CLOSED_STAGES for closed_from in OPEN_STAGES
]
# A move as the service writes it: the fields the target stage needs, and nothing else.
MOVE: Final = (
    "UPDATE app.applications SET stage = :to, stage_entered_at = now(), "
    "rejection_reason = CASE WHEN :to = 'rejected' THEN 'skills_mismatch' END, "
    "withdrawal_reason = CASE WHEN :to = 'withdrawn' THEN 'personal' END, "
    "closed_note = NULL, "
    "closed_from_stage = CASE WHEN :to IN ('rejected', 'withdrawn') THEN stage END, "
    "employee_id = CASE WHEN :to = 'hired' THEN CAST(:employee AS uuid) END, "
    "hired_at = CASE WHEN :to = 'hired' THEN now() END "
    "WHERE id = :application"
)


def source_name(stage: str, closed_from: str | None) -> str:
    return stage if closed_from is None else f"{stage} from {closed_from}"


def expected_outcome(stage: str, closed_from: str | None, to: str) -> str:
    cell = TABLE[stage][STAGES.index(to)]
    if cell == "r":
        return MOVED if to == closed_from else STAGE_REFUSED
    return MOVED if cell == "+" else STAGE_REFUSED


@pytest.fixture(scope="module")
def pipeline(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded company with one open job and an application for every source."""
    copy = copy_database(admin_url, roles, company_template.name)
    yield copy
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def ids(pipeline: Database) -> dict[str, Any]:
    """The applications by source name, and two employees: one hired, one to hire."""
    people = persona_principals(pipeline.owner_url)
    arjun, meera = people[Persona.ARJUN], people[Persona.MEERA]
    hired = someone(pipeline.owner_url, "u.role = 'employee'")
    to_hire = someone(
        pipeline.owner_url, "u.role = 'employee' AND e.id <> %s", (hired.employee_id,)
    )
    found: dict[str, Any] = {"to_hire": to_hire.employee_id}
    with psycopg.connect(libpq_url(pipeline.owner_url)) as conn:
        job = add_requisition(conn, hiring_manager_id=arjun.employee_id, created_by=meera.user_id)
        for number, (stage, closed_from) in enumerate(SOURCES):
            candidate = add_candidate(conn, "Probe", f"Candidate{number}")
            found[source_name(stage, closed_from)] = add_application(
                conn,
                requisition_id=job,
                candidate_id=candidate,
                stage=stage,
                closed_from=closed_from,
                employee_id=hired.employee_id if stage == "hired" else None,
            )
    return found


async def run_as_system(
    sessions: async_sessionmaker[AsyncSession], statement: str, params: dict[str, Any]
) -> str:
    """Run one statement as the system in a transaction that is rolled back.

    Returns:
        `moved` if it changed one row, else the SQLSTATE that refused it.
    """
    async with sessions() as session:
        session.info[CONTEXT_KEY] = system_context("test")
        try:
            result = await session.execute(text(statement), params)
        except DBAPIError as exc:
            return sqlstate(exc) or "unknown"
        finally:
            await session.rollback()
    assert result.rowcount == 1
    return MOVED


async def run_once(url: str, statement: str, params: dict[str, Any]) -> str:
    """Run one statement as the system on its own connection; see `run_as_system`."""
    async with one_connection(url) as sessions:
        return await run_as_system(sessions, statement, params)


@pytest.mark.parametrize(
    ("stage", "closed_from"),
    SOURCES,
    ids=[source_name(stage, closed_from) for stage, closed_from in SOURCES],
)
async def test_the_trigger_lets_through_exactly_the_moves_of_the_table(
    pipeline: Database, ids: dict[str, Any], stage: str, closed_from: str | None
) -> None:
    application = ids[source_name(stage, closed_from)]
    targets = [to for to in STAGES if to != stage]

    async with one_connection(pipeline.app_url) as sessions:
        outcomes = {
            to: await run_as_system(
                sessions, MOVE, {"to": to, "employee": ids["to_hire"], "application": application}
            )
            for to in targets
        }

    assert outcomes == {to: expected_outcome(stage, closed_from, to) for to in targets}


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ("employee_id = NULL, hired_at = now()", "without an employee"),
        ("employee_id = CAST(:employee AS uuid), hired_at = NULL", "without a hire time"),
    ],
)
async def test_hired_needs_an_employee_and_a_hire_time(
    pipeline: Database, ids: dict[str, Any], fields: str, why: str
) -> None:
    # The fields are this module's constants.
    statement = f"UPDATE app.applications SET stage = 'hired', {fields} WHERE id = :application"  # noqa: S608

    outcome = await run_once(
        pipeline.app_url, statement, {"employee": ids["to_hire"], "application": ids["offer"]}
    )

    assert outcome == CHECK_VIOLATION, why


async def test_a_close_records_the_stage_it_closed_from(
    pipeline: Database, ids: dict[str, Any]
) -> None:
    statement = (
        "UPDATE app.applications SET stage = 'rejected', rejection_reason = 'no_show', "
        "closed_from_stage = 'applied' WHERE id = :application"
    )

    outcome = await run_once(pipeline.app_url, statement, {"application": ids["interview"]})

    assert outcome == STAGE_REFUSED


async def test_where_a_closed_application_reopens_changes_only_with_its_stage(
    pipeline: Database, ids: dict[str, Any]
) -> None:
    statement = "UPDATE app.applications SET closed_from_stage = 'offer' WHERE id = :application"

    outcome = await run_once(
        pipeline.app_url, statement, {"application": ids["rejected from applied"]}
    )

    assert outcome == STAGE_REFUSED


async def test_a_change_that_keeps_the_stage_is_no_move(
    pipeline: Database, ids: dict[str, Any]
) -> None:
    statement = (
        "UPDATE app.applications SET stage = stage, closed_note = 'Asked to wait a month.' "
        "WHERE id = :application"
    )

    outcome = await run_once(
        pipeline.app_url, statement, {"application": ids["withdrawn from screening"]}
    )

    assert outcome == MOVED


async def test_inserts_are_not_guarded(pipeline: Database, ids: dict[str, Any]) -> None:
    # The seed writes applications at every stage; only moves are guarded.
    statement = (
        "INSERT INTO app.applications (requisition_id, candidate_id, stage, stage_entered_at, "
        "source, employee_id, hired_at, applied_at, created_at, updated_at, version) "
        "SELECT a.requisition_id, c.id, 'hired', now(), 'sourced', CAST(:employee AS uuid), "
        "now(), now(), now(), now(), 1 FROM app.applications a, app.candidates c "
        "WHERE a.id = :application AND c.email = 'probe.extra@example.com'"
    )
    with psycopg.connect(libpq_url(pipeline.owner_url)) as conn:
        add_candidate(conn, "Probe", "Extra")

    outcome = await run_once(
        pipeline.app_url, statement, {"employee": ids["to_hire"], "application": ids["applied"]}
    )

    assert outcome == MOVED


def test_the_guard_holds_for_the_schema_owner_too(pipeline: Database, ids: dict[str, Any]) -> None:
    with (
        psycopg.connect(libpq_url(pipeline.owner_url)) as conn,
        pytest.raises(psycopg.Error) as refused,
    ):
        conn.execute("UPDATE app.applications SET stage = 'offer' WHERE id = %s", (ids["applied"],))

    assert refused.value.sqlstate == STAGE_REFUSED


def test_the_sources_cover_every_cell_of_the_table() -> None:
    covered = {(stage, to) for stage, _ in SOURCES for to in STAGES}

    assert covered == {(stage, to) for stage in STAGES for to in STAGES}
    assert all(len(row) == len(STAGES) for row in TABLE.values())
    assert set(TABLE) == set(STAGES)
