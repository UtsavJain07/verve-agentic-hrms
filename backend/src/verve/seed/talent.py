"""The "talent" part of the demo data: grades, review cycles, goals and announcements.

The grade ladder L1 to L9 (the grades the company part uses); two review cycles around the
anchor date: the previous half closed, with every review completed and everyone with a manager on
its 9-box, and the anchor's half active, with about a third of the self reviews in (Priya's and
another of Arjun's reports' among them, so Arjun has reviews to write); two or three goals with
two or three key results for everyone still here (Priya's first one always of the active half and
under way, so Priya has a key result to check in on whatever the anchor); and a handful of
announcements by Meera and Kabir: a pinned important post for everyone, posts for a department and
for an office, a scheduled post and a draft, with reactions from the people who can see them.

It follows the payroll part, with its own random and id streams, so the earlier parts' rows stay
as they are. It reads the people already stored, so a database seeded before talent existed gets
it on `verve seed --if-empty`; a cycle whose half already has one is left out, and the pin goes
to the seeded post only when no published post holds it. Rows are written as the services would
have written them, without the events and audit entries of their history.
"""

import random
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME, Clock
from verve.core.db import rows_changed, session_clock
from verve.core.ids import IdFactory
from verve.core.security import Role
from verve.modules.comms.models import Announcement as PostRow
from verve.modules.comms.models import (
    AnnouncementPriority,
    AnnouncementStatus,
    AudienceKind,
    ReactionKind,
)
from verve.modules.comms.models import AnnouncementReaction as ReactionRow
from verve.modules.identity.models import User
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.org.grades import GradeRow
from verve.modules.org.models import Department, Employee, EmployeeStatus, Location
from verve.modules.performance.models import CycleKind, CycleStatus, GoalStatus, ReviewStatus
from verve.modules.performance.models import Goal as GoalRow
from verve.modules.performance.models import KeyResult as KeyResultRow
from verve.modules.performance.models import NineBoxPlacement as PlacementRow
from verve.modules.performance.models import Review as ReviewRow
from verve.modules.performance.models import ReviewCycle as CycleRow
from verve.modules.performance.ninebox import SUGGESTED_PERFORMANCE
from verve.modules.performance.service import cycle_name, half_of

GRADES: Final = (
    ("L1", "Trainee"),
    ("L2", "Associate"),
    ("L3", "Professional"),
    ("L4", "Senior Professional"),
    ("L5", "Lead"),
    ("L6", "Manager"),
    ("L7", "Senior Manager"),
    ("L8", "Director"),
    ("L9", "Executive"),
)
# The first half of the year ends with June.
LAST_MONTH_OF_H1: Final = 6
# The ladder was set up this many days before the anchor.
LADDER_AGE_DAYS: Final = (400, 900)
# Cycles: reviews open a few days into the half; the previous half's self reviews were due two
# weeks before its end and it closed a week after; the current half's are due in a few weeks.
OPENS_AFTER: Final = timedelta(days=3)
PREVIOUS_SELF_DUE_BEFORE_END: Final = timedelta(days=14)
PREVIOUS_CLOSED_AFTER_END: Final = timedelta(days=7)
SELF_DUE_AFTER_ANCHOR: Final = timedelta(days=18)
MANAGER_DUE_AFTER_SELF: Final = timedelta(days=14)
SELF_SUBMITTED_SHARE: Final = 1 / 3
# Managers' ratings, 1 to 5, and how far people's own ratings stray from them.
RATING_WEIGHTS: Final = {1: 4, 2: 14, 3: 44, 4: 28, 5: 10}
SELF_RATING_SHIFTS: Final = (-1, 0, 0, 1)
# 9-box potential, by performance.
POTENTIAL_WEIGHTS: Final = {1: (50, 40, 10), 2: (25, 55, 20), 3: (15, 45, 40)}
PLACEMENT_NOTE_SHARE: Final = 0.25
PERSONAL_GOAL_SHARE: Final = 0.15
SET_BY_MANAGER_SHARE: Final = 0.3
DROPPED_SHARE: Final = 0.05
# A goal under way has a first key result short of its target.
UNDER_WAY_AT_MOST: Final = 0.95
REACTED_SHARE: Final = (0.15, 0.4)
SECOND_REACTION_SHARE: Final = 0.2
REACTION_WEIGHTS: Final = {
    ReactionKind.THUMBS_UP: 40,
    ReactionKind.HEART: 20,
    ReactionKind.PARTY: 20,
    ReactionKind.CLAP: 15,
    ReactionKind.BULB: 5,
}
SELF_TEXTS: Final = (
    "Delivered my main projects on time and picked up on-call duties for the team.",
    "Focused on quality this half: fewer bugs reached customers and reviews got faster.",
    "Mentored two newer colleagues while keeping my own work on track.",
    "Learned a lot this half, and I would like to own a larger piece of work next half.",
    "Some deadlines slipped early on, but the second quarter went much better.",
)
MANAGER_TEXTS: Final = {
    "low": (
        "Estimates and updates on delays need to improve; we agreed on a plan for next half.",
        "A difficult half. The basics are there, and we will meet every two weeks to get back "
        "on track.",
    ),
    "mid": (
        "A solid contributor who should take on more ownership next half.",
        "Reliable and easy to work with; the next step is leading a piece of work end to end.",
    ),
    "high": (
        "Consistently strong: risks are raised early and the work is always followed through.",
        "An outstanding half, and a generous mentor to the people around them.",
    ),
}
PLACEMENT_NOTES: Final = (
    "Ready for a larger scope next half.",
    "Strong delivery; growth depends on stepping up as a mentor.",
    "New to the role; revisit after the next cycle.",
    "Discussed in calibration; agreed with the skip-level manager.",
)


@dataclass(frozen=True, slots=True)
class KeyResultSpec:
    """A key result of a goal template: what is measured, from where to where."""

    title: str
    start: Decimal
    target: Decimal
    unit: str | None


@dataclass(frozen=True, slots=True)
class GoalSpec:
    """A goal template and the key results it may have."""

    title: str
    description: str
    key_results: tuple[KeyResultSpec, ...]


def _kr(title: str, start: str, target: str, unit: str | None) -> KeyResultSpec:
    return KeyResultSpec(title, Decimal(start), Decimal(target), unit)


GOALS: Final = (
    GoalSpec(
        "Ship the planned roadmap items",
        "Deliver what the team committed to for this half.",
        (
            _kr("Roadmap items shipped", "0", "6", "items"),
            _kr("Customer-reported bugs fixed", "0", "20", "bugs"),
            _kr("Releases without a rollback", "0", "10", "releases"),
        ),
    ),
    GoalSpec(
        "Improve customer satisfaction",
        "Make every customer conversation count.",
        (
            _kr("CSAT score", "78", "90", "%"),
            _kr("Tickets resolved within a day", "60", "85", "%"),
            _kr("Average first response time", "8", "2", "hours"),
        ),
    ),
    GoalSpec(
        "Grow my skills",
        "Learn something new and share it with the team.",
        (
            _kr("Courses completed", "0", "3", "courses"),
            _kr("Talks given to the team", "0", "2", "talks"),
            _kr("Certifications earned", "0", "1", None),
        ),
    ),
    GoalSpec(
        "Reduce our cycle time",
        "Get work from start to customers faster.",
        (
            _kr("Days from start to release", "12", "7", "days"),
            _kr("Pull requests reviewed within a day", "55", "90", "%"),
            _kr("Automated test coverage", "62", "80", "%"),
        ),
    ),
    GoalSpec(
        "Strengthen hiring",
        "Help the company find great colleagues.",
        (
            _kr("Interviews conducted", "0", "12", "interviews"),
            _kr("Referrals made", "0", "3", "referrals"),
            _kr("Interview feedback within a day", "50", "95", "%"),
        ),
    ),
    GoalSpec(
        "Improve our documentation",
        "Make it easy for anyone to find answers on their own.",
        (
            _kr("Pages rewritten", "0", "15", "pages"),
            _kr("Docs satisfaction", "60", "80", "%"),
            _kr("Questions answered by the docs", "30", "60", "%"),
        ),
    ),
    GoalSpec(
        "Grow the pipeline",
        "Find and win more of the right customers.",
        (
            _kr("Qualified leads", "0", "40", "leads"),
            _kr("Deals closed", "0", "8", "deals"),
            _kr("Win rate", "18", "25", "%"),
        ),
    ),
    GoalSpec(
        "Mentor newer colleagues",
        "Help the people who joined recently settle in quickly.",
        (
            _kr("Mentoring sessions held", "0", "12", "sessions"),
            _kr("Onboarding guides updated", "0", "2", "guides"),
            _kr("Mentee satisfaction", "3.5", "4.5", None),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class PostSpec:
    """A seeded announcement.

    Attributes:
        title: Its title.
        body: Its Markdown text.
        author: Who wrote it.
        status: Published, scheduled or draft.
        days: Published this many days before the anchor; scheduled this many days after it.
        priority: Normal or important.
        pinned: Whether it is the pinned post.
        department: The code of the department it is for, if any.
        location: The name of the office it is for, if any.
    """

    title: str
    body: str
    author: Persona
    status: AnnouncementStatus
    days: int
    priority: AnnouncementPriority = AnnouncementPriority.NORMAL
    pinned: bool = False
    department: str | None = None
    location: str | None = None


PUBLISHED = AnnouncementStatus.PUBLISHED
PINNED_POST: Final = PostSpec(
    "Health insurance enrolment closes on Friday",
    "Please review your dependants and top-up options in the benefits portal before "
    "**Friday, 6 pm**.\n\n- Add or remove dependants\n- Choose a top-up plan\n"
    "- Download the policy summary\n\nQuestions? Write to the People Ops team.",
    Persona.MEERA,
    PUBLISHED,
    2,
    AnnouncementPriority.IMPORTANT,
    pinned=True,
)
DEPARTMENT_POST: Final = PostSpec(
    "New laptops for Engineering",
    "Laptop refreshes for the Engineering team start next week. IT will email each person a "
    "slot; please bring your old machine along.",
    Persona.KABIR,
    PUBLISHED,
    6,
    department="ENG",
)
LOCATION_POST: Final = PostSpec(
    "Pune Office: power maintenance on Saturday",
    "The building runs on backup power from 8 am to 2 pm on Saturday. The office stays open, "
    "but the pantry and the meeting-room screens will be off.",
    Persona.KABIR,
    PUBLISHED,
    4,
    location="Pune Office",
)
EXTRA_POSTS: Final = (
    PostSpec(
        "The review cycle is open",
        "Self reviews are open in **Performance**. Write yours by the due date; the manager's "
        "review follows.",
        Persona.MEERA,
        PUBLISHED,
        9,
    ),
    PostSpec(
        "Welcome to our new joiners",
        "A warm welcome to everyone who joined this month. Drop by the People Ops desk for a "
        "welcome kit.",
        Persona.MEERA,
        PUBLISHED,
        12,
    ),
    PostSpec(
        "Office celebrations next Friday",
        "Join us in the cafeteria at 4 pm for snacks, music and a short quiz. Remote colleagues "
        "can join the video call from the calendar invite.",
        Persona.KABIR,
        PUBLISHED,
        15,
    ),
)
SCHEDULED_POST: Final = PostSpec(
    "Year-end holiday calendar",
    "The office holidays for the year end are in the **Leave** calendar. Plan your time off "
    "early so teams can cover for each other.",
    Persona.MEERA,
    AnnouncementStatus.SCHEDULED,
    3,
)
DRAFT_POST: Final = PostSpec(
    "Updated travel policy",
    "Draft: the travel policy changes from next quarter. Bookings go through the travel desk, "
    "and receipts are uploaded within a week.",
    Persona.KABIR,
    AnnouncementStatus.DRAFT,
    0,
)


@dataclass(frozen=True, slots=True)
class Person:
    """A stored person, with what this part needs to know about them."""

    id: uuid.UUID
    code: str
    email: str
    manager_id: uuid.UUID | None
    department_id: uuid.UUID
    location_id: uuid.UUID
    join_date: date
    exit_date: date | None
    status: EmployeeStatus
    user_id: uuid.UUID | None

    @property
    def current(self) -> bool:
        """Whether they still work here."""
        return self.status is not EmployeeStatus.EXITED

    def employed_on(self, day: date) -> bool:
        """Whether `day` is within their employment."""
        return self.join_date <= day and (self.exit_date is None or day <= self.exit_date)


@dataclass(frozen=True, slots=True)
class Cycle:
    """A review cycle to write, or one already stored."""

    id: uuid.UUID
    kind: CycleKind
    year: int
    starts_on: date
    ends_on: date
    stored_before: bool


class TalentSeed:
    """Writes the talent part for the people in the session's database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.
    """

    def __init__(self, session: AsyncSession, *, seed: int, anchor: date) -> None:
        self._session = session
        self._anchor = anchor
        self._now = datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)
        self._clock: Clock = session_clock(session)
        # Generators of its own, so this part's rows do not depend on what was seeded before.
        self._rng = random.Random(f"{seed}:talent")  # noqa: S311 - reproducible on purpose
        self._ids = IdFactory(self._clock, random.Random(f"{seed}:talent:ids"), "seed")  # noqa: S311
        self._people: dict[uuid.UUID, Person] = {}
        self._by_email: dict[str, Person] = {}
        self._hr_users: list[uuid.UUID] = []
        self._written = 0

    async def store(self) -> int:
        """Write the part; return how many rows it wrote."""
        people = await self._load_people()
        await self._store_grades()
        previous, current = await self._cycles()
        if not previous.stored_before:
            await self._store_closed_cycle(previous, people)
        if not current.stored_before:
            await self._store_active_cycle(current, people)
        await self._store_goals(current, people)
        await self._store_posts(people)
        return self._written

    async def _load_people(self) -> list[Person]:
        users = {
            employee_id: (user_id, role, active)
            for employee_id, user_id, role, active in await self._session.execute(
                select(User.employee_id, User.id, User.role, User.is_active).order_by(User.id)
            )
            if employee_id is not None
        }
        people = []
        for row in await self._session.scalars(select(Employee).order_by(Employee.code)):
            user_id = users[row.id][0] if row.id in users else None
            people.append(
                Person(
                    id=row.id,
                    code=row.code,
                    email=row.work_email,
                    manager_id=row.manager_id,
                    department_id=row.department_id,
                    location_id=row.location_id,
                    join_date=row.join_date,
                    exit_date=row.exit_date,
                    status=row.status,
                    user_id=user_id,
                )
            )
        self._people = {person.id: person for person in people}
        self._by_email = {person.email: person for person in people}
        # HR signs for people without a manager: Meera, or Rohan for Meera; then anyone in HR.
        personas = [self._persona(Persona.MEERA), self._persona(Persona.ROHAN)]
        self._hr_users = [person.user_id for person in personas if person and person.user_id]
        self._hr_users += [
            user_id
            for user_id, role, active in users.values()
            if role is Role.HR and active and user_id not in self._hr_users
        ]
        return people

    def _persona(self, persona: Persona) -> Person | None:
        return self._by_email.get(PERSONA_EMAILS[persona])

    def _hr_for(self, person: Person) -> uuid.UUID:
        """The HR user who acts for `person`: never themselves.

        Raises:
            LookupError: If no active HR user but `person` can sign in.
        """
        for user_id in self._hr_users:
            if user_id != person.user_id:
                return user_id
        raise LookupError("The talent part needs an active HR user to sign for people.")

    def _signer(self, person: Person) -> uuid.UUID:
        """The user who acts for `person` as their manager: the manager, or HR without one."""
        manager = self._people.get(person.manager_id) if person.manager_id else None
        if manager is not None and manager.user_id is not None:
            return manager.user_id
        return self._hr_for(person)

    # The grade ladder

    async def _store_grades(self) -> None:
        set_up = self._now - timedelta(days=self._rng.randint(*LADDER_AGE_DAYS))
        rows = [
            {"code": code, "rank": rank, "name": name, "created_at": set_up}
            for rank, (code, name) in enumerate(GRADES, start=1)
        ]
        result = await self._session.execute(
            pg_insert(GradeRow).values(rows).on_conflict_do_nothing()
        )
        self._written += rows_changed(result)

    # Review cycles and reviews

    async def _cycles(self) -> tuple[Cycle, Cycle]:
        """Return the previous half's cycle and the anchor's, stored or to be written."""
        kind = CycleKind.H1 if self._anchor.month <= LAST_MONTH_OF_H1 else CycleKind.H2
        halves = [
            (CycleKind.H2, self._anchor.year - 1)
            if kind is CycleKind.H1
            else (CycleKind.H1, self._anchor.year),
            (kind, self._anchor.year),
        ]
        stored = {
            (row.kind, row.year): row.id for row in await self._session.scalars(select(CycleRow))
        }
        cycles = []
        for half, year in halves:
            starts_on, ends_on = half_of(half, year)
            known = stored.get((half, year))
            cycle_id = known if known is not None else self._ids.new()
            cycles.append(Cycle(cycle_id, half, year, starts_on, ends_on, known is not None))
        return cycles[0], cycles[1]

    async def _store_closed_cycle(self, cycle: Cycle, people: Sequence[Person]) -> None:
        opened = self._at(cycle.starts_on + OPENS_AFTER, time(10, 0))
        self_due = cycle.ends_on - PREVIOUS_SELF_DUE_BEFORE_END
        closed = min(
            self._at(cycle.ends_on + PREVIOUS_CLOSED_AFTER_END, time(18, 0)),
            self._now - timedelta(hours=1),
        )
        await self._store_cycle(
            cycle, CycleStatus.CLOSED, opened, closed=closed, due=(self_due, cycle.ends_on)
        )
        reviews: list[dict[str, Any]] = []
        placements: list[dict[str, Any]] = []
        for person in people:
            if not (person.employed_on(opened.date()) and person.employed_on(cycle.ends_on)):
                continue
            rating = self._weighted(RATING_WEIGHTS)
            self_at = self._at(
                self_due - timedelta(days=self._rng.randint(0, 20)), self._working_hours()
            )
            manager_day = min(
                cycle.ends_on, self_at.date() + timedelta(days=self._rng.randint(1, 14))
            )
            manager_at = self._at(manager_day, self._working_hours())
            reviews.append(
                self._review(cycle, person, opened)
                | self._self_review(self_at)
                | {
                    "status": ReviewStatus.COMPLETED,
                    "manager_rating": rating,
                    "manager_text": self._rng.choice(MANAGER_TEXTS[_band(rating)]),
                    "manager_submitted_at": manager_at,
                    "completed_by": self._signer(person),
                    "updated_at": manager_at,
                    "version": 3,
                }
            )
            if person.manager_id is not None:
                placed = min(
                    closed - timedelta(hours=1),
                    manager_at
                    + timedelta(days=self._rng.randint(1, 5), hours=self._rng.randint(0, 8)),
                )
                placements.append(self._placement(cycle, person, rating, placed))
        await self._insert(ReviewRow, reviews)
        await self._insert(PlacementRow, placements)

    async def _store_active_cycle(self, cycle: Cycle, people: Sequence[Person]) -> None:
        latest = self._now - timedelta(hours=1)
        opened = min(self._at(cycle.starts_on + OPENS_AFTER, time(10, 0)), latest)
        self_due = max(self._anchor + SELF_DUE_AFTER_ANCHOR, cycle.starts_on)
        manager_due = self_due + MANAGER_DUE_AFTER_SELF
        await self._store_cycle(
            cycle, CycleStatus.ACTIVE, opened, closed=None, due=(self_due, manager_due)
        )
        submitted = self._submitted(people, opened.date())
        reviews: list[dict[str, Any]] = []
        for person in people:
            if not person.employed_on(opened.date()):
                continue
            review = self._review(cycle, person, opened)
            if person.id in submitted:
                review |= self._self_review(
                    self._between(max(opened, latest - timedelta(days=30)), latest)
                )
                review |= {"status": ReviewStatus.MANAGER_PENDING, "version": 2}
                review["updated_at"] = review["self_submitted_at"]
            reviews.append(review)
        await self._insert(ReviewRow, reviews)

    def _submitted(self, people: Sequence[Person], opened: date) -> set[uuid.UUID]:
        """Return who has submitted their self review.

        Priya, another of Arjun's reports and about a third of the rest have; the other personas
        have theirs to write, and leavers never wrote theirs.
        """
        personas = {self._persona(persona) for persona in Persona} - {None}
        priya, arjun = self._persona(Persona.PRIYA), self._persona(Persona.ARJUN)
        submitted = {priya.id} if priya is not None and priya.employed_on(opened) else set()
        others = [
            person
            for person in people
            if person.current and person.employed_on(opened) and person not in personas
        ]
        if arjun is not None:
            reports = [person for person in others if person.manager_id == arjun.id]
            if reports:
                submitted.add(self._rng.choice(reports).id)
        submitted |= {person.id for person in others if self._rng.random() < SELF_SUBMITTED_SHARE}
        return submitted

    async def _store_cycle(
        self,
        cycle: Cycle,
        status: CycleStatus,
        opened: datetime,
        *,
        closed: datetime | None,
        due: tuple[date, date],
    ) -> None:
        """Write a cycle opened at `opened`; `due` is when self and managers' reviews are due."""
        self_due, manager_due = due
        await self._insert(
            CycleRow,
            [
                {
                    "id": cycle.id,
                    "name": cycle_name(cycle.kind, cycle.year),
                    "kind": cycle.kind,
                    "year": cycle.year,
                    "starts_on": cycle.starts_on,
                    "ends_on": cycle.ends_on,
                    "self_due": self_due,
                    "manager_due": manager_due,
                    "status": status,
                    "activated_at": opened,
                    "closed_at": closed,
                    "created_at": opened - timedelta(days=self._rng.randint(1, 10)),
                    "updated_at": closed or opened,
                    "version": 3 if closed else 2,
                }
            ],
        )

    def _review(self, cycle: Cycle, person: Person, opened: datetime) -> dict[str, Any]:
        return {
            "id": self._ids.new(),
            "cycle_id": cycle.id,
            "employee_id": person.id,
            "reviewer_id": person.manager_id,
            "status": ReviewStatus.SELF_PENDING,
            "self_rating": None,
            "self_text": None,
            "self_submitted_at": None,
            "manager_rating": None,
            "manager_text": None,
            "manager_submitted_at": None,
            "completed_by": None,
            "created_at": opened,
            "updated_at": opened,
            "version": 1,
        }

    def _self_review(self, submitted_at: datetime) -> dict[str, Any]:
        rating = self._weighted(RATING_WEIGHTS) + self._rng.choice(SELF_RATING_SHIFTS)
        return {
            "self_rating": max(1, min(5, rating)),
            "self_text": self._rng.choice(SELF_TEXTS),
            "self_submitted_at": submitted_at,
        }

    def _placement(
        self, cycle: Cycle, person: Person, rating: int, placed: datetime
    ) -> dict[str, Any]:
        performance = SUGGESTED_PERFORMANCE[rating]
        potential = self._rng.choices((1, 2, 3), POTENTIAL_WEIGHTS[performance])[0]
        noted = self._rng.random() < PLACEMENT_NOTE_SHARE
        return {
            "id": self._ids.new(),
            "cycle_id": cycle.id,
            "employee_id": person.id,
            "performance": performance,
            "potential": potential,
            "note": self._rng.choice(PLACEMENT_NOTES) if noted else None,
            "placed_by": self._signer(person),
            "created_at": placed,
            "updated_at": placed,
            "version": 1,
        }

    # Goals and key results

    async def _store_goals(self, cycle: Cycle, people: Sequence[Person]) -> None:
        latest = self._now - timedelta(hours=1)
        earliest = min(self._at(cycle.starts_on, time(10, 0)), latest - timedelta(days=1))
        goals: list[dict[str, Any]] = []
        key_results: list[dict[str, Any]] = []
        priya = self._persona(Persona.PRIYA)
        for person in people:
            if not person.current:
                continue
            for index, spec in enumerate(self._rng.sample(GOALS, self._rng.randint(2, 3))):
                # Priya's first goal is always one of this half's and under way, whatever the
                # anchor: the demo's check-in has a key result to work on.
                under_way = index == 0 and priya is not None and person.id == priya.id
                joined = min(max(earliest, self._at(person.join_date, time(9, 0))), latest)
                created = self._between(joined, latest)
                changed = self._between(created, latest)
                goal_id = self._ids.new()
                chosen = self._rng.sample(spec.key_results, self._rng.randint(2, 3))
                fractions = [self._fraction() for _ in chosen]
                if under_way:
                    fractions[0] = min(fractions[0], UNDER_WAY_AT_MOST)
                key_results += [
                    self._key_result(goal_id, order, kr, fraction, (created, changed))
                    for order, (kr, fraction) in enumerate(zip(chosen, fractions, strict=True))
                ]
                personal = self._rng.random() < PERSONAL_GOAL_SHARE and not under_way
                status = self._goal_status(fractions)
                goals.append(
                    {
                        "id": goal_id,
                        "employee_id": person.id,
                        "cycle_id": None if personal else cycle.id,
                        "title": spec.title,
                        "description": spec.description,
                        "status": GoalStatus.ACTIVE if under_way else status,
                        "due_on": (
                            self._anchor + timedelta(days=self._rng.randint(30, 120))
                            if personal
                            else cycle.ends_on
                        ),
                        "created_by": self._goal_author(person),
                        "created_at": created,
                        "updated_at": changed,
                        "version": self._rng.randint(1, 4),
                    }
                )
        await self._insert(GoalRow, goals)
        await self._insert(KeyResultRow, key_results)

    def _fraction(self) -> float:
        """How far a key result has come: some not started, some done, most in between."""
        draw = self._rng.random()
        if draw < 0.15:  # noqa: PLR2004 - shares of a single draw
            return 0.0
        if draw > 0.85:  # noqa: PLR2004
            return self._rng.uniform(1.0, 1.1)
        return self._rng.uniform(0.1, 0.95)

    def _goal_status(self, fractions: Sequence[float]) -> GoalStatus:
        if self._rng.random() < DROPPED_SHARE:
            return GoalStatus.DROPPED
        return GoalStatus.DONE if all(value >= 1 for value in fractions) else GoalStatus.ACTIVE

    def _goal_author(self, person: Person) -> uuid.UUID:
        """The owner set most goals; their manager set some."""
        manager = self._people.get(person.manager_id) if person.manager_id else None
        by_manager = self._rng.random() < SET_BY_MANAGER_SHARE
        if manager is not None and manager.user_id is not None and by_manager:
            return manager.user_id
        return person.user_id if person.user_id is not None else self._signer(person)

    def _key_result(
        self,
        goal_id: uuid.UUID,
        order: int,
        spec: KeyResultSpec,
        fraction: float,
        written: tuple[datetime, datetime],
    ) -> dict[str, Any]:
        """Return a key result `fraction` of the way to its target, created and changed then."""
        created, changed = written
        current = spec.start + (spec.target - spec.start) * Decimal(str(round(fraction, 4)))
        whole = spec.start == spec.start.to_integral() and spec.target == spec.target.to_integral()
        step = Decimal(1) if whole else Decimal("0.1")
        return {
            "id": self._ids.new(),
            "goal_id": goal_id,
            "title": spec.title,
            "start_value": spec.start,
            "target_value": spec.target,
            "current_value": current.quantize(step),
            "unit": spec.unit,
            "sort_order": order,
            "created_at": created,
            "updated_at": changed,
            "version": 1 if fraction == 0 else self._rng.randint(2, 4),
        }

    # Announcements and reactions

    async def _store_posts(self, people: Sequence[Person]) -> None:
        extras = self._rng.sample(EXTRA_POSTS, self._rng.randint(1, len(EXTRA_POSTS)))
        specs = [PINNED_POST, DEPARTMENT_POST, LOCATION_POST, *extras, SCHEDULED_POST, DRAFT_POST]
        pinned_taken = await self._session.scalar(
            select(PostRow.id).where(PostRow.pinned, PostRow.status == PUBLISHED).limit(1)
        )
        departments = dict(
            (await self._session.execute(select(Department.code, Department.id))).all()
        )
        locations = dict((await self._session.execute(select(Location.name, Location.id))).all())
        posts: list[dict[str, Any]] = []
        reactions: list[dict[str, Any]] = []
        for spec in specs:
            author = self._persona(spec.author)
            if author is None or author.user_id is None:
                continue
            audience, audience_ids = AudienceKind.EVERYONE, []
            if spec.department is not None and spec.department in departments:
                audience, audience_ids = AudienceKind.DEPARTMENTS, [departments[spec.department]]
            if spec.location is not None and spec.location in locations:
                audience, audience_ids = AudienceKind.LOCATIONS, [locations[spec.location]]
            post = self._post(spec, author, audience, audience_ids)
            post["pinned"] = spec.pinned and pinned_taken is None
            posts.append(post)
            if spec.status is PUBLISHED:
                reactions += self._reactions(post, people)
        await self._insert(PostRow, posts)
        await self._insert(ReactionRow, reactions)

    def _post(
        self, spec: PostSpec, author: Person, audience: AudienceKind, audience_ids: list[uuid.UUID]
    ) -> dict[str, Any]:
        latest = self._now - timedelta(hours=1)
        published = publish_at = notified = None
        if spec.status is PUBLISHED:
            published = min(
                self._at(self._anchor - timedelta(days=spec.days), self._working_hours()), latest
            )
            written = published - timedelta(hours=self._rng.randint(1, 48))
            changed, version = published, 2
            if spec.priority is AnnouncementPriority.IMPORTANT:
                notified = published
        elif spec.status is AnnouncementStatus.SCHEDULED:
            publish_at = self._at(self._anchor + timedelta(days=spec.days), time(10, 0))
            written = latest - timedelta(days=1, hours=self._rng.randint(0, 8))
            changed, version = written + timedelta(minutes=self._rng.randint(5, 50)), 2
        else:
            written = latest - timedelta(days=2, hours=self._rng.randint(0, 8))
            changed, version = written, 1
        return {
            "id": self._ids.new(),
            "title": spec.title,
            "body_md": spec.body,
            "priority": spec.priority,
            "pinned": False,
            "audience": audience,
            "audience_ids": audience_ids,
            "status": spec.status,
            "publish_at": publish_at,
            "published_at": published,
            "notified_at": notified,
            "author_id": author.user_id,
            "created_at": written,
            "updated_at": changed,
            "version": version,
        }

    def _reactions(self, post: dict[str, Any], people: Sequence[Person]) -> list[dict[str, Any]]:
        """Reactions from some of the people who can see a published post, after it went out."""
        audience, places = post["audience"], set(post["audience_ids"])
        readers = sorted(
            person.user_id
            for person in people
            if person.current
            and person.user_id is not None
            and (
                audience is AudienceKind.EVERYONE
                or (audience is AudienceKind.DEPARTMENTS and person.department_id in places)
                or (audience is AudienceKind.LOCATIONS and person.location_id in places)
            )
        )
        if not readers:
            return []
        count = max(1, round(len(readers) * self._rng.uniform(*REACTED_SHARE)))
        latest = self._now - timedelta(minutes=1)
        rows: list[dict[str, Any]] = []
        for user_id in self._rng.sample(readers, min(count, len(readers))):
            kinds = {self._weighted(REACTION_WEIGHTS)}
            if self._rng.random() < SECOND_REACTION_SHARE:
                kinds.add(self._weighted(REACTION_WEIGHTS))
            rows.extend(
                {
                    "announcement_id": post["id"],
                    "user_id": user_id,
                    "kind": kind,
                    "created_at": self._between(post["published_at"], latest),
                }
                for kind in sorted(kinds)
            )
        return rows

    # Helpers

    async def _insert(self, model: type[Any], rows: list[dict[str, Any]]) -> None:
        if rows:
            await self._session.execute(insert(model), rows)
            self._written += len(rows)

    def _weighted[KeyT](self, weights: dict[KeyT, int]) -> KeyT:
        return self._rng.choices(list(weights), list(weights.values()))[0]

    def _working_hours(self) -> time:
        return time(self._rng.randint(9, 17), self._rng.randint(0, 59))

    def _between(self, start: datetime, end: datetime) -> datetime:
        """A moment from `start` to `end`, to the second; `start` when the range is empty."""
        seconds = int((end - start).total_seconds())
        return start + timedelta(seconds=self._rng.randint(0, seconds)) if seconds > 0 else start

    @staticmethod
    def _at(day: date, moment: time) -> datetime:
        """A company-time moment of `day`, as an instant in UTC."""
        return datetime.combine(day, moment, tzinfo=COMPANY_TZ).astimezone(UTC)


def _band(rating: int) -> str:
    """The kind of text a manager's rating comes with."""
    if rating <= 2:  # noqa: PLR2004 - ratings 1 and 2 are low, 4 and 5 high
        return "low"
    return "mid" if rating == 3 else "high"  # noqa: PLR2004


async def store_talent(session: AsyncSession, *, seed: int, anchor: date) -> int:
    """Write the talent part for the people already in the database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.

    Returns:
        How many rows it wrote.
    """
    return await TalentSeed(session, seed=seed, anchor=anchor).store()
