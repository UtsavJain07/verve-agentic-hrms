"""Writes the planned demo company to a database, as the schema owner.

The demo data comes in parts: the company itself (people, teams, pay, sign-ins), then time and
leave, then payroll, then talent (grades, reviews, goals and announcements), then recruiting (jobs,
candidates, interviews and offers), then onboarding (joiners' and leavers' checklists), then
knowledge (the policy library, embedded through the gateway the seed is given), then the
assistant's part (absences for it to notice). The seed runs in
one transaction with an explicit `system` context, a frozen clock at the anchor date and seeded id
factories, so the same seed, anchor and gateway give byte-identical rows. It writes one audit
event describing the run.

A database that already has data is refused, emptied first (`reset`), or given only the parts
it lacks (`if_empty`): a company seeded before a part existed gets that part on upgrade. People
the seed did not create never get demo data. Concurrent seeds take turns.
"""

import random
import uuid
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Final

from sqlalchemy import TextClause, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.llm import Gateway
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
from verve.seed.agent import store_agent
from verve.seed.company import (
    CURRENCY,
    DEPARTMENTS,
    HEAD_LEVEL,
    LOCATIONS,
    CompanyPlan,
    PersonPlan,
    plan_company,
)
from verve.seed.knowledge import store_knowledge
from verve.seed.onboarding import store_onboarding
from verve.seed.payroll import store_payroll
from verve.seed.recruiting import store_recruiting
from verve.seed.screening import store_screening
from verve.seed.talent import store_talent
from verve.seed.timeoff import store_time_and_leave

SEED_STATEMENT_TIMEOUT_MS: Final = 120_000
# Every table the seed fills, and every table that refers to them: a reset empties exactly these.
# A new table that refers to one of them belongs here too; until it is added, the reset fails
# instead of quietly emptying it.
SEEDED_TABLES: Final = (
    "ai.guardrail_events",
    "ai.mcp_actions",
    "ai.mcp_calls",
    "app.personal_access_tokens",
    "langgraph.checkpoint_writes",
    "langgraph.checkpoint_blobs",
    "langgraph.checkpoints",
    "ai.agent_feedback",
    "ai.agent_actions",
    "ai.agent_events",
    "ai.agent_messages",
    "ai.agent_runs",
    "ai.agent_threads",
    "app.analytics_pins",
    "ai.analytics_queries",
    "ai.rag_answers",
    "ai.llm_calls",
    "app.document_chunks",
    "app.document_versions",
    "app.documents",
    "app.checklist_tasks",
    "app.checklists",
    "app.checklist_template_tasks",
    "app.checklist_templates",
    "app.fairness_pairs",
    "app.fairness_audits",
    "app.screening_evidence",
    "app.screening_scores",
    "app.screenings",
    "app.screening_batches",
    "app.job_rubrics",
    "app.resume_guard_checks",
    "app.resume_profiles",
    "app.offers",
    "app.offer_templates",
    "app.scorecard_ratings",
    "app.scorecards",
    "app.interview_panelists",
    "app.interviews",
    "app.resumes",
    "app.files",
    "app.application_moves",
    "app.applications",
    "app.candidates",
    "app.requisitions",
    "app.email_outbox",
    "app.notifications",
    "app.notification_preferences",
    "app.domain_events",
    "app.approvals",
    "app.payslip_lines",
    "app.payslips",
    "app.payroll_anomalies",
    "app.payroll_run_totals",
    "app.payroll_runs",
    "app.bank_change_requests",
    "app.salary_structures",
    "app.announcement_reactions",
    "app.announcements",
    "app.ninebox_placements",
    "app.reviews",
    "app.key_results",
    "app.goals",
    "app.review_cycles",
    "app.grades",
    "app.availability",
    "app.leave_requests",
    "app.leave_ledger",
    "app.leave_locks",
    "app.leave_types",
    "app.regularisations",
    "app.attendance",
    "app.holidays",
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


class SeedPart(StrEnum):
    """The parts of the demo data, in the order they are written."""

    COMPANY = "company"
    TIME_AND_LEAVE = "time-and-leave"
    PAYROLL = "payroll"
    TALENT = "talent"
    RECRUITING = "recruiting"
    SCREENING = "screening"
    ONBOARDING = "onboarding"
    KNOWLEDGE = "knowledge"
    AGENT = "agent"


def _seeded(part: SeedPart) -> TextClause:
    """Whether an earlier seed run wrote `part`, by its audit event."""
    return text(
        "SELECT EXISTS (SELECT 1 FROM audit.audit_log WHERE action = 'seed.generated' "
        "AND after -> 'parts' @> jsonb_build_array(CAST(:part AS text)))"
    ).bindparams(part=part.value)


# A part is present when any of the tables only it (or HR) fills has rows. Attendance is not one
# of them: anyone can clock in. Payroll, talent, recruiting, screening, onboarding, knowledge and
# the assistant's part are present when a seed run wrote them: their tables come with later
# migrations, and people fill them as soon as they use those features.
_PRESENT: Final = {
    SeedPart.COMPANY: text(
        "SELECT EXISTS (SELECT 1 FROM app.employees) OR EXISTS (SELECT 1 FROM app.users) "
        "OR EXISTS (SELECT 1 FROM app.departments) OR EXISTS (SELECT 1 FROM app.locations)"
    ),
    SeedPart.TIME_AND_LEAVE: text(
        "SELECT EXISTS (SELECT 1 FROM app.leave_types) OR EXISTS (SELECT 1 FROM app.holidays) "
        "OR EXISTS (SELECT 1 FROM app.leave_ledger)"
    ),
    SeedPart.PAYROLL: _seeded(SeedPart.PAYROLL),
    SeedPart.TALENT: _seeded(SeedPart.TALENT),
    SeedPart.RECRUITING: _seeded(SeedPart.RECRUITING),
    SeedPart.SCREENING: _seeded(SeedPart.SCREENING),
    SeedPart.ONBOARDING: _seeded(SeedPart.ONBOARDING),
    SeedPart.KNOWLEDGE: _seeded(SeedPart.KNOWLEDGE),
    SeedPart.AGENT: _seeded(SeedPart.AGENT),
}
# Whether the people in the database came from the seed; only then may parts be added to them.
_SEEDED_BEFORE: Final = text(
    "SELECT EXISTS (SELECT 1 FROM audit.audit_log WHERE action = 'seed.generated')"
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
        outcome: Whether anything was written, or the run skipped a database that had it all.
        people: How many people the written parts cover.
        parts: The parts written.
    """

    outcome: SeedOutcome
    people: int
    parts: tuple[SeedPart, ...] = ()


class DatabaseNotEmptyError(RuntimeError):
    """The database already has people; seed it with `--reset` or `--if-empty`."""


async def seed_database(  # noqa: PLR0913 - keyword-only, one per command-line option
    url: str,
    *,
    seed: int,
    size: int,
    anchor: date,
    gateway: Gateway,
    if_empty: bool = False,
    reset: bool = False,
) -> SeedResult:
    """Generate the demo company and write it.

    Args:
        url: The schema owner's direct database URL.
        seed: The random seed.
        size: How many people.
        anchor: The anchor date of the history.
        gateway: The gateway that embeds the policy library's passages.
        if_empty: Write only the parts the database lacks; skip it, without error, when it has
            them all.
        reset: Empty the seeded tables (people, users, sessions, time and leave, events, audit
            log) first.

    Returns:
        What the run did.

    Raises:
        ValueError: If the size is out of range.
        DatabaseNotEmptyError: If the database has data and neither flag is set.
    """
    # Planned before connecting, so a size out of range fails fast.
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
                parts = tuple(SeedPart)
            else:
                parts = await _missing_parts(session, if_empty=if_empty)
                if not parts:
                    return SeedResult(SeedOutcome.SKIPPED, 0)
            people = await store_parts(session, plan, parts, gateway=gateway)
    finally:
        await engine.dispose()
    return SeedResult(SeedOutcome.SEEDED, people, parts)


async def _missing_parts(session: AsyncSession, *, if_empty: bool) -> tuple[SeedPart, ...]:
    """Return the parts to write into a database that was not reset.

    Raises:
        DatabaseNotEmptyError: If the database has data and `if_empty` is not set.
    """
    missing = tuple([part for part in SeedPart if not await session.scalar(_PRESENT[part])])
    if len(missing) == len(SeedPart):
        return missing
    if not if_empty:
        raise DatabaseNotEmptyError(
            "The database already has data: pass --if-empty to add only what it lacks, or "
            "--reset to replace it."
        )
    if SeedPart.COMPANY not in missing and not await session.scalar(_SEEDED_BEFORE):
        return ()
    return missing


async def store_parts(
    session: AsyncSession, plan: CompanyPlan, parts: tuple[SeedPart, ...], *, gateway: Gateway
) -> int:
    """Write the given parts of the planned company and audit the run.

    Args:
        session: A session of the schema owner, in a `system` context.
        plan: The company; its people are written only with the company part.
        parts: The parts to write, in `SeedPart` order.
        gateway: The gateway that embeds the policy library's passages.

    Returns:
        How many people the written parts cover.
    """
    people = len(plan.people)
    if SeedPart.COMPANY in parts:
        await store_company(session, plan)
    elif SeedPart.TIME_AND_LEAVE not in parts:
        # The later parts cover everyone the database already holds.
        people = await session.scalar(select(func.count()).select_from(Employee)) or 0
    if SeedPart.TIME_AND_LEAVE in parts:
        people = await store_time_and_leave(session, seed=plan.seed, anchor=plan.anchor)
    if SeedPart.PAYROLL in parts:
        await store_payroll(session, seed=plan.seed, anchor=plan.anchor)
    if SeedPart.TALENT in parts:
        await store_talent(session, seed=plan.seed, anchor=plan.anchor)
    if SeedPart.RECRUITING in parts:
        await store_recruiting(session, seed=plan.seed, anchor=plan.anchor)
    if SeedPart.SCREENING in parts:
        await store_screening(session, seed=plan.seed, anchor=plan.anchor)
    if SeedPart.ONBOARDING in parts:
        await store_onboarding(session, seed=plan.seed, anchor=plan.anchor)
    if SeedPart.KNOWLEDGE in parts:
        await store_knowledge(session, seed=plan.seed, anchor=plan.anchor, gateway=gateway)
    if SeedPart.AGENT in parts:
        await store_agent(session, seed=plan.seed, anchor=plan.anchor)
    await audit.record(
        session,
        action="seed.generated",
        entity_type="seed",
        entity_id=None,
        after={
            "seed": plan.seed,
            "anchor_date": plan.anchor,
            "people": people,
            "parts": [part.value for part in parts],
        },
    )
    return people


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
