"""Tables of the performance module (migration 0012); the grade ladder lives in `org.grades`."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final

from sqlalchemy import ForeignKey, Numeric, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum

# Start, target and current values of a key result: up to twelve digits and two decimals.
VALUE: Final = Numeric(14, 2)


class CycleKind(StrEnum):
    """Which half of the year a review cycle covers: January to June, or July to December."""

    H1 = "h1"
    H2 = "h2"


class CycleStatus(StrEnum):
    """Where a review cycle stands: being prepared, open for reviews, or over."""

    DRAFT = "draft"
    ACTIVE = "active"
    CLOSED = "closed"


class GoalStatus(StrEnum):
    """Whether a goal is being worked on, achieved, or given up."""

    ACTIVE = "active"
    DONE = "done"
    DROPPED = "dropped"


class ReviewStatus(StrEnum):
    """Where a review stands: waiting for the self review, then the manager's, then done."""

    SELF_PENDING = "self_pending"
    MANAGER_PENDING = "manager_pending"
    COMPLETED = "completed"


class ReviewCycle(Entity, Base):
    """A half-yearly review cycle.

    Attributes:
        name: Its name, such as `H1 2026`.
        kind: Which half of the year.
        year: The year.
        starts_on: The first day of the half.
        ends_on: The last day of the half.
        self_due: When self reviews are due.
        manager_due: When managers' reviews are due.
        status: Draft, active or closed.
        activated_at: When its reviews were created.
        closed_at: When it stopped taking reviews.
    """

    __tablename__ = "review_cycles"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    name: Mapped[str]
    kind: Mapped[CycleKind] = mapped_column(TextEnum(CycleKind))
    year: Mapped[int] = mapped_column(SmallInteger)
    starts_on: Mapped[date]
    ends_on: Mapped[date]
    self_due: Mapped[date]
    manager_due: Mapped[date]
    status: Mapped[CycleStatus] = mapped_column(TextEnum(CycleStatus))
    activated_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]


class Goal(Entity, Base):
    """Someone's goal; its progress comes from its key results.

    Attributes:
        employee_id: Whose goal it is.
        cycle_id: The review cycle it counts towards, if any.
        title: What is to be achieved.
        description: More about it.
        status: Active, done or dropped.
        due_on: When it should be achieved.
        created_by: The user who set it: the owner, a manager above them, or HR.
    """

    __tablename__ = "goals"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.review_cycles.id"))
    title: Mapped[str]
    description: Mapped[str | None]
    status: Mapped[GoalStatus] = mapped_column(TextEnum(GoalStatus))
    due_on: Mapped[date | None]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))


class KeyResult(Entity, Base):
    """A measurable result of a goal, moving from a start value towards a target.

    Attributes:
        goal_id: The goal.
        title: What is measured.
        start_value: Where it started.
        target_value: Where it should get to; never equal to the start.
        current_value: Where it is now; a check-in changes it.
        unit: The unit of the values, such as `%` or `deals`.
        sort_order: Its place among the goal's key results.
    """

    __tablename__ = "key_results"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    goal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.goals.id"))
    title: Mapped[str]
    start_value: Mapped[Decimal] = mapped_column(VALUE)
    target_value: Mapped[Decimal] = mapped_column(VALUE)
    current_value: Mapped[Decimal] = mapped_column(VALUE)
    unit: Mapped[str | None]
    sort_order: Mapped[int] = mapped_column(SmallInteger)


class Review(Entity, Base):
    """One person's review in a cycle: their self review, then their reviewer's.

    Attributes:
        cycle_id: The cycle.
        employee_id: Who is reviewed.
        reviewer_id: Their manager when the cycle was activated; `None` means HR reviews them.
        status: Where it stands.
        self_rating: The reviewee's rating of themselves, 1 to 5.
        self_text: The reviewee's assessment.
        self_submitted_at: When the reviewee submitted it.
        manager_rating: The reviewer's rating, 1 to 5.
        manager_text: The reviewer's assessment.
        manager_submitted_at: When the review was completed.
        completed_by: The user who completed it: the reviewer, or someone in HR.
    """

    __tablename__ = "reviews"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    cycle_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.review_cycles.id"))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.employees.id"))
    status: Mapped[ReviewStatus] = mapped_column(TextEnum(ReviewStatus))
    self_rating: Mapped[int | None] = mapped_column(SmallInteger)
    self_text: Mapped[str | None]
    self_submitted_at: Mapped[datetime | None]
    manager_rating: Mapped[int | None] = mapped_column(SmallInteger)
    manager_text: Mapped[str | None]
    manager_submitted_at: Mapped[datetime | None]
    completed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))


class NineBoxPlacement(Entity, Base):
    """Where someone sits on the 9-box of a cycle.

    Attributes:
        cycle_id: The cycle.
        employee_id: Who is placed.
        performance: Performance, 1 (low) to 3 (high), across the grid.
        potential: Potential, 1 (low) to 3 (high), up the grid.
        note: Why, for the calibration discussion.
        placed_by: The user who placed or last moved them.
    """

    __tablename__ = "ninebox_placements"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    cycle_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.review_cycles.id"))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    performance: Mapped[int] = mapped_column(SmallInteger)
    potential: Mapped[int] = mapped_column(SmallInteger)
    note: Mapped[str | None]
    placed_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
