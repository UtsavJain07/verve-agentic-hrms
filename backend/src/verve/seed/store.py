"""Writes the planned demo company to a database, as the schema owner.

The seed runs in one transaction with an explicit `system` context, a frozen clock at the anchor
date and a seeded id factory, so the same seed and anchor give byte-identical rows. It writes one
audit event describing the run. A database that already has people is refused, skipped
(`if_empty`) or emptied first (`reset`); concurrent seeds take turns.
"""

import random
import uuid
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Final

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import FrozenClock
from verve.core.context import system_context
from verve.core.db import make_engine, make_session_factory, session_ids, transaction
from verve.core.ids import IdFactory
from verve.modules.audit import service as audit
from verve.modules.identity.models import User
from verve.modules.org.models import (
    Compensation,
    Department,
    Employee,
    EmployeePrivate,
    EmployeeStatus,
    JobChange,
    JobHistory,
    Location,
)
from verve.modules.org.tiles import tile_color
from verve.seed.company import (
    CURRENCY,
    DEPARTMENTS,
    HEAD_LEVEL,
    LOCATIONS,
    CompanyPlan,
    PersonPlan,
    plan_company,
)

SEED_STATEMENT_TIMEOUT_MS: Final = 120_000
# Every table the seed fills, and every table that refers to them: a reset empties exactly these.
# A new table that refers to one of them belongs here too; until it is added, the reset fails
# instead of quietly emptying it.
SEEDED_TABLES: Final = (
    "app.idempotency_keys",
    "app.refresh_tokens",
    "app.users",
    "app.job_history",
    "app.compensations",
    "app.employee_private",
    "app.reporting_closure",
    "app.employees",
    "app.departments",
    "app.locations",
    "audit.audit_log",
)
_HAS_DATA: Final = text(
    "SELECT EXISTS (SELECT 1 FROM app.employees) OR EXISTS (SELECT 1 FROM app.users) "
    "OR EXISTS (SELECT 1 FROM app.departments) OR EXISTS (SELECT 1 FROM app.locations)"
)
# No CASCADE: PostgreSQL then refuses to empty a table that a table missing from the list still
# refers to, rather than emptying that table as well.
_RESET: Final = text(f"TRUNCATE {', '.join(SEEDED_TABLES)} RESTART IDENTITY")


class SeedOutcome(StrEnum):
    """What a seed run did."""

    SEEDED = "seeded"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class SeedResult:
    """The result of a seed run.

    Attributes:
        outcome: Whether the company was written or the run skipped a non-empty database.
        people: How many people were written.
    """

    outcome: SeedOutcome
    people: int


class DatabaseNotEmptyError(RuntimeError):
    """The database already has people; seed it with `--reset` or `--if-empty`."""


async def seed_database(  # noqa: PLR0913 - keyword-only, one per command-line option
    url: str, *, seed: int, size: int, anchor: date, if_empty: bool = False, reset: bool = False
) -> SeedResult:
    """Generate the demo company and write it.

    Args:
        url: The schema owner's direct database URL.
        seed: The random seed.
        size: How many people.
        anchor: The anchor date of the history.
        if_empty: Skip, without error, a database that already has data.
        reset: Empty the seeded tables (people, users, sessions, audit log) first.

    Returns:
        What the run did.

    Raises:
        ValueError: If the size is out of range.
        DatabaseNotEmptyError: If the database has data and neither flag is set.
    """
    plan = plan_company(seed, size, anchor)
    engine = make_engine(url)
    clock = FrozenClock(anchor)
    # Predictable on purpose: the seed exists to reproduce the same rows.
    ids = IdFactory(clock, random.Random(f"{seed}:seed"), "seed")  # noqa: S311
    sessions = make_session_factory(
        engine, clock=clock, ids=ids, statement_timeout_ms=SEED_STATEMENT_TIMEOUT_MS
    )
    try:
        async with transaction(sessions, system_context("seed")) as session:
            # Two seeds started together (two deploys, say) take turns; the second sees data.
            lock_key = func.hashtextextended("verve.seed", 0)
            await session.execute(select(func.pg_advisory_xact_lock(lock_key)))
            if reset:
                await session.execute(_RESET)
            elif await session.scalar(_HAS_DATA):
                if if_empty:
                    return SeedResult(SeedOutcome.SKIPPED, 0)
                raise DatabaseNotEmptyError(
                    "The database already has data: pass --if-empty to leave it as it is, or "
                    "--reset to replace it."
                )
            await store_company(session, plan)
    finally:
        await engine.dispose()
    return SeedResult(SeedOutcome.SEEDED, len(plan.people))


@dataclass(frozen=True, slots=True)
class _Keys:
    """The ids drawn for the planned rows."""

    employees: dict[int, uuid.UUID]
    departments: dict[str, uuid.UUID]
    locations: dict[str, uuid.UUID]

    def employee(self, person: PersonPlan) -> uuid.UUID:
        return self.employees[person.index]

    def manager(self, person: PersonPlan) -> uuid.UUID | None:
        return None if person.manager is None else self.employees[person.manager]


async def store_company(session: AsyncSession, plan: CompanyPlan) -> None:
    """Write a planned company in the session's transaction.

    Ids are drawn up front, in a fixed order, so departments can name their heads before the
    heads exist (that foreign key is checked at commit). People are written level by level, so
    each manager is in the reporting hierarchy before their reports.

    Args:
        session: A session of the schema owner, in a `system` context.
        plan: The company.
    """
    ids = session_ids(session)
    keys = _Keys(
        locations={spec.city: ids.new() for spec in LOCATIONS},
        departments={spec.code: ids.new() for spec in DEPARTMENTS},
        employees={person.index: ids.new() for person in plan.people},
    )
    heads = {
        person.department: keys.employee(person)
        for person in plan.people
        if person.level == HEAD_LEVEL
    }
    session.add_all(
        Location(
            id=keys.locations[spec.city],
            name=spec.name,
            city=spec.city,
            state_code=spec.state_code,
            timezone=spec.timezone,
        )
        for spec in LOCATIONS
    )
    session.add_all(
        Department(
            id=keys.departments[spec.code],
            name=spec.name,
            code=spec.code,
            parent_id=None,
            head_employee_id=heads[spec.code],
            hue=spec.hue,
        )
        for spec in DEPARTMENTS
    )
    await session.flush()
    for level in sorted({person.level for person in plan.people}):
        session.add_all(_employee(person, keys) for person in plan.people if person.level == level)
        await session.flush()
    for person in plan.people:
        session.add(_user(person, keys))
        session.add(EmployeePrivate(employee_id=keys.employee(person), **person.private))
        session.add_all(_pay(person, keys))
        session.add_all(_job_history(person, keys))
    await session.flush()
    await audit.record(
        session,
        action="seed.generated",
        entity_type="seed",
        entity_id=None,
        after={"seed": plan.seed, "anchor_date": plan.anchor, "people": len(plan.people)},
    )


def _employee(person: PersonPlan, keys: _Keys) -> Employee:
    hue = next(spec.hue for spec in DEPARTMENTS if spec.code == person.department)
    return Employee(
        id=keys.employee(person),
        code=person.code,
        first_name=person.first_name,
        last_name=person.last_name,
        preferred_name=None,
        work_email=person.email,
        title=person.title,
        grade=person.grade,
        department_id=keys.departments[person.department],
        location_id=keys.locations[person.city],
        manager_id=keys.manager(person),
        employment_type=person.employment_type,
        status=person.status,
        join_date=person.join_date,
        exit_date=person.exit_date,
        exit_reason=person.exit_reason,
        skills=list(person.skills),
        tile_color=tile_color(hue, person.code),
    )


def _user(person: PersonPlan, keys: _Keys) -> User:
    return User(
        email=person.email,
        password_hash=None,
        role=person.role,
        is_active=person.status is not EmployeeStatus.EXITED,
        employee_id=keys.employee(person),
        last_login_at=None,
    )


def _pay(person: PersonPlan, keys: _Keys) -> list[Compensation]:
    return [
        Compensation(
            employee_id=keys.employee(person),
            effective_from=revision.effective_from,
            annual_ctc=revision.annual_ctc,
            currency=CURRENCY,
            reason=revision.reason,
        )
        for revision in person.pay
    ]


def _job_history(person: PersonPlan, keys: _Keys) -> list[JobHistory]:
    """Joining, a promotion if any, and an exit if any; all in the person's current team."""
    events = [(person.join_date, JobChange.JOIN)]
    if person.promoted_on is not None:
        events.append((person.promoted_on, JobChange.PROMOTION))
    if person.exit_date is not None:
        events.append((person.exit_date, JobChange.EXIT))
    rows = []
    for effective_from, reason in events:
        before_promotion = reason is JobChange.JOIN and person.promoted_on is not None
        rows.append(
            JobHistory(
                employee_id=keys.employee(person),
                effective_from=effective_from,
                department_id=keys.departments[person.department],
                title=(person.previous_title or person.title) if before_promotion else person.title,
                grade=(person.previous_grade or person.grade) if before_promotion else person.grade,
                manager_id=keys.manager(person),
                location_id=keys.locations[person.city],
                reason=reason,
            )
        )
    return rows
