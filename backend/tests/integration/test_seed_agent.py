"""The assistant's part of the seeded company: a short week for Arjun's on-call rotation."""

import asyncio
import random
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any, Final, LiteralString

import pytest

from testkit.ai import fake_gateway
from testkit.databases import Database, Roles, create_database, drop_database, fetch_all
from verve.core.clock import FrozenClock
from verve.core.context import system_context
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.ids import IdFactory
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.ops.migrations import run_migrations
from verve.seed.agent import grade_number, next_week
from verve.seed.company import plan_company
from verve.seed.store import (
    SEED_STATEMENT_TIMEOUT_MS,
    SeedOutcome,
    SeedPart,
    seed_database,
    store_parts,
)

ARJUN: Final = PERSONA_EMAILS[Persona.ARJUN]
PERSONAS: Final = tuple(PERSONA_EMAILS.values())
SMALL_SIZE: Final = 40
SMALL_SEED: Final = 7
# The two of Arjun's reports the part sends on leave: the two highest request codes.
AGENT_REQUESTS: LiteralString = (
    "SELECT r.code, e.work_email::text, e.grade, e.join_date, e.manager_id = m.id, r.status, "
    "r.start_date, r.end_date, r.days, t.code, a.status, a.approver_id = m.id, "
    "u.employee_id = m.id FROM app.leave_requests r "
    "JOIN app.employees e ON e.id = r.employee_id "
    "JOIN app.leave_types t ON t.id = r.leave_type_id "
    "JOIN app.approvals a ON a.subject_id = r.id "
    "JOIN app.users u ON u.id = a.decided_by "
    "CROSS JOIN (SELECT id FROM app.employees WHERE work_email = %s) m "
    "ORDER BY r.code DESC LIMIT 2"
)
# Arjun's direct reports who hold the pager, and how many of them are out on a day.
ROTATION: LiteralString = (
    "SELECT e.code, e.grade, e.join_date, "
    "EXISTS (SELECT 1 FROM app.availability v WHERE v.employee_id = e.id "
    "AND v.status = 'approved' AND %s BETWEEN v.starts_on AND v.ends_on) "
    "FROM app.employees e JOIN app.employees m ON m.id = e.manager_id "
    "WHERE m.work_email = %s AND e.status <> 'exited'"
)


def rows(database: Database, query: LiteralString, *params: Any) -> list[tuple[Any, ...]]:
    return fetch_all(database.owner_url, query, params)


def test_next_week_is_monday_to_friday_after_the_anchors_week(anchor: date) -> None:
    assert next_week(anchor) == [date(2026, 11, day) for day in range(2, 7)]
    # A Saturday or a Sunday anchor looks at the week that follows it too.
    assert next_week(date(2026, 10, 31))[0] == date(2026, 11, 2)
    assert next_week(date(2026, 11, 1))[0] == date(2026, 11, 2)


@pytest.mark.parametrize(("grade", "number"), [("L3", 3), ("L10", 10), ("Intern", 0), ("L", 0)])
def test_grade_number_reads_the_level(grade: str, number: int) -> None:
    assert grade_number(grade) == number


def test_two_of_arjuns_engineers_are_out_on_the_same_days_next_week(
    company: Database, anchor: date
) -> None:
    found = rows(company, AGENT_REQUESTS, ARJUN)

    assert len(found) == 2
    week = next_week(anchor)
    people = {row[1] for row in found}
    assert len(people) == 2
    assert not people & set(PERSONAS)
    for (
        _code,
        _email,
        grade,
        join_date,
        reports_to_arjun,
        status,
        start,
        end,
        days,
        leave_type,
        approval,
        arjun_approves,
        arjun_decided,
    ) in found:
        assert reports_to_arjun
        assert grade_number(grade) >= 3
        assert join_date <= week[0] - timedelta(days=90)
        assert status == approval == "approved"
        assert arjun_approves
        assert arjun_decided
        assert (start, end) == (date(2026, 11, 5), date(2026, 11, 6))
        assert days == 2
        assert leave_type in {"CL", "EL"}


def test_the_absences_leave_the_rotation_below_the_policys_five(company: Database) -> None:
    on_thursday = rows(company, ROTATION, date(2026, 11, 5), ARJUN)
    rotation = [
        (code, out)
        for code, grade, join_date, out in on_thursday
        if grade_number(grade) >= 3 and join_date <= date(2026, 11, 2) - timedelta(days=90)
    ]
    policy = rows(
        company,
        "SELECT count(*) FROM app.document_chunks c JOIN app.documents d "
        "ON d.id = c.document_id WHERE d.doc_key = 'on-call-policy' "
        "AND c.content LIKE '%%A rotation needs at least five people%%'",
    )

    assert len(rotation) >= 5
    assert sum(out for _, out in rotation) >= 2
    assert len(rotation) - sum(out for _, out in rotation) < 5
    assert policy[0][0] >= 1


def test_the_absences_are_written_as_the_services_write_approved_leave(
    company: Database,
) -> None:
    codes = [row[0] for row in rows(company, AGENT_REQUESTS, ARJUN)]
    written = rows(
        company,
        "SELECT r.code, v.status, v.starts_on = r.start_date AND v.ends_on = r.end_date, "
        "l.entry_type, l.days = -r.days, l.ref_type, "
        "(SELECT count(*) FROM app.attendance d WHERE d.employee_id = r.employee_id "
        "AND d.status = 'on_leave' AND d.work_date BETWEEN r.start_date AND r.end_date) "
        "FROM app.leave_requests r JOIN app.availability v ON v.request_id = r.id "
        "JOIN app.leave_ledger l ON l.ref_id = r.id WHERE r.code = ANY(%s) ORDER BY r.code",
        codes,
    )

    assert [row[0] for row in written] == sorted(codes)
    assert all(
        row[1:] == ("approved", True, "consume", True, "leave_request", 2) for row in written
    )


@pytest.fixture
def migrated(admin_url: str, roles: Roles) -> Iterator[Database]:
    database = create_database(admin_url, roles)
    run_migrations(database.owner_url)
    yield database
    drop_database(admin_url, database.name)


async def store_before_the_agent_part(database: Database, anchor: date) -> None:
    """Write every part but the assistant's, as a version without it did."""
    plan = plan_company(SMALL_SEED, SMALL_SIZE, anchor)
    engine = make_engine(database.owner_url)
    clock = FrozenClock(anchor)
    ids = IdFactory(clock, random.Random(f"{SMALL_SEED}:seed"), "seed")
    sessions = make_session_factory(
        engine, clock=clock, ids=ids, statement_timeout_ms=SEED_STATEMENT_TIMEOUT_MS
    )
    earlier = tuple(part for part in SeedPart if part is not SeedPart.AGENT)
    try:
        async with transaction(sessions, system_context("seed")) as session:
            await store_parts(session, plan, earlier, gateway=fake_gateway())
    finally:
        await engine.dispose()


async def test_if_empty_adds_the_part_to_a_company_seeded_before_it(
    migrated: Database, anchor: date
) -> None:
    await store_before_the_agent_part(migrated, anchor)
    before = await asyncio.to_thread(
        rows, migrated, "SELECT count(*), max(code) FROM app.leave_requests"
    )

    result = await seed_database(
        migrated.owner_url,
        seed=SMALL_SEED,
        size=SMALL_SIZE,
        anchor=anchor,
        gateway=fake_gateway(),
        if_empty=True,
    )

    assert result.outcome is SeedOutcome.SEEDED
    assert result.parts == (SeedPart.AGENT,)
    added = await asyncio.to_thread(rows, migrated, AGENT_REQUESTS, ARJUN)
    (count, highest), *_ = before
    assert sorted(row[0] for row in added) == [
        f"LV-{int(highest.removeprefix('LV-')) + number:04d}" for number in (1, 2)
    ]
    assert all(row[5] == "approved" and row[4] for row in added)
    total = await asyncio.to_thread(rows, migrated, "SELECT count(*) FROM app.leave_requests")
    assert total[0][0] == count + 2
