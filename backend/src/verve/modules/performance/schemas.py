"""Request and response bodies of review cycles, goals and key results, reviews and the 9-box.

Key-result values and progress are decimals sent as strings, such as `"62.5"`, like every other
decimal of the API. Progress is a percentage from `"0.0"` to `"100.0"`, worked out when read: a
key result's is how far its current value has moved from the start towards the target, and a
goal's is the mean of its key results' (0 without any), each rounded once to 0.1, half up.

Partial updates (`...Update`) change only the fields the request sends; sending `null` clears an
optional field and is refused for a required one.
"""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from verve.core.schemas import Instant
from verve.modules.org.schemas import EmployeeCard
from verve.modules.performance.models import CycleKind, CycleStatus, GoalStatus, ReviewStatus

CycleName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=60)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=140)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
ReviewText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=20, max_length=5000)
]
NineBoxNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=280)]
Year = Annotated[int, Field(ge=2000, le=2100)]
Rating = Annotated[int, Field(ge=1, le=5, description="1 (lowest) to 5 (highest).")]
# A 9-box axis: 1 low, 2 moderate, 3 high.
Level = Annotated[int, Field(ge=1, le=3, description="1 (low), 2 (moderate) or 3 (high).")]
# What the database column holds: up to twelve digits before the point and two after it.
Value = Annotated[Decimal, Field(max_digits=14, decimal_places=2)]
SortOrder = Annotated[int, Field(ge=0, le=32767)]

GoalScope = Literal["mine", "team", "all"]
"""Whose goals: your own, your reporting subtree's, or all you may see."""
ReviewScope = Literal["mine", "to_write", "team", "all"]
"""Which reviews of a cycle: yours, those waiting for you to write, your subtree's, or all."""

# Fields of partial updates that `null` may clear.
CLEARABLE_CYCLE_FIELDS: Final = frozenset[str]()
CLEARABLE_GOAL_FIELDS: Final = frozenset({"description", "cycle_id", "due_on"})
CLEARABLE_KEY_RESULT_FIELDS: Final = frozenset({"unit"})


def _refuse_nulls(model: BaseModel, clearable: frozenset[str]) -> None:
    for field in sorted(model.model_fields_set - clearable):
        if getattr(model, field) is None:
            raise ValueError(f"{field} cannot be null; leave it out to keep the current value")


class ReviewCycle(BaseModel):
    """A half-yearly review cycle.

    Attributes:
        id: Its id.
        name: Its name, such as `H1 2026`.
        kind: `h1` (January to June) or `h2` (July to December).
        year: The year.
        starts_on: The first day of the half.
        ends_on: The last day of the half.
        self_due: When self reviews are due.
        manager_due: When managers' reviews are due.
        status: `draft`, `active` (open for reviews) or `closed`.
        activated_at: When its reviews were created.
        closed_at: When it stopped taking reviews.
        version: For `If-Match`.
    """

    id: uuid.UUID
    name: str
    kind: CycleKind
    year: int
    starts_on: dt.date
    ends_on: dt.date
    self_due: dt.date
    manager_due: dt.date
    status: CycleStatus
    activated_at: Instant | None
    closed_at: Instant | None
    version: int


class ReviewCycleCreate(BaseModel):
    """A new review cycle (HR), created as a draft.

    Its dates follow from the half: H1 runs from 1 January to 30 June, H2 from 1 July to
    31 December.

    Attributes:
        kind: Which half of the year.
        year: The year.
        self_due: When self reviews are due: on or after the first day of the half.
        manager_due: When managers' reviews are due: on or after `self_due`.
        name: Its name; `H1 2026`, say, when left out.
    """

    kind: CycleKind
    year: Year
    self_due: dt.date
    manager_due: dt.date
    name: CycleName | None = None


class ReviewCycleUpdate(BaseModel):
    """Changes to a review cycle (HR). The due dates change only while it is a draft.

    Attributes:
        name: Its name.
        self_due: When self reviews are due.
        manager_due: When managers' reviews are due.
    """

    name: CycleName | None = None
    self_due: dt.date | None = None
    manager_due: dt.date | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        _refuse_nulls(self, CLEARABLE_CYCLE_FIELDS)
        return self


class KeyResult(BaseModel):
    """A measurable result of a goal.

    Attributes:
        id: Its id.
        goal_id: Its goal.
        title: What is measured.
        start_value: Where it started.
        target_value: Where it should get to.
        current_value: Where it is now.
        unit: The unit of the values, such as `%` or `deals`.
        sort_order: Its place among the goal's key results.
        progress: How far it has come from start to target, `"0.0"` to `"100.0"`.
        version: For `If-Match`.
    """

    id: uuid.UUID
    goal_id: uuid.UUID
    title: str
    start_value: Decimal
    target_value: Decimal
    current_value: Decimal
    unit: str | None
    sort_order: int
    progress: Decimal
    version: int


class KeyResultCreate(BaseModel):
    """A new key result of a goal.

    Attributes:
        title: What is measured.
        start_value: Where it starts.
        target_value: Where it should get to; it must differ from the start.
        current_value: Where it is now; the start value when left out.
        unit: The unit of the values.
        sort_order: Its place among the goal's key results; after the others when left out.
    """

    title: Title
    start_value: Value
    target_value: Value
    current_value: Value | None = None
    unit: Unit | None = None
    sort_order: SortOrder | None = None

    @model_validator(mode="after")
    def _refuse_no_distance(self) -> Self:
        if self.target_value == self.start_value:
            raise ValueError("target_value must differ from start_value")
        return self


class KeyResultUpdate(BaseModel):
    """Changes to a key result; a check-in sends only `current_value`.

    Attributes:
        title: What is measured.
        start_value: Where it started.
        target_value: Where it should get to; it must still differ from the start.
        current_value: Where it is now.
        unit: The unit; `null` clears it.
        sort_order: Its place among the goal's key results.
    """

    title: Title | None = None
    start_value: Value | None = None
    target_value: Value | None = None
    current_value: Value | None = None
    unit: Unit | None = None
    sort_order: SortOrder | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        _refuse_nulls(self, CLEARABLE_KEY_RESULT_FIELDS)
        return self


class Goal(BaseModel):
    """Someone's goal and its key results.

    Attributes:
        id: Its id.
        employee: Whose goal it is.
        cycle_id: The review cycle it counts towards, if any.
        title: What is to be achieved.
        description: More about it.
        status: `active`, `done` or `dropped`.
        due_on: When it should be achieved.
        progress: The mean progress of its key results, `"0.0"` to `"100.0"`.
        key_results: Its key results, in order.
        can_edit: Whether you may change it and its key results: it is yours, someone's in your
            reporting subtree, or you are in HR.
        created_at: When it was set.
        updated_at: When it last changed.
        version: For `If-Match`.
    """

    id: uuid.UUID
    employee: EmployeeCard
    cycle_id: uuid.UUID | None
    title: str
    description: str | None
    status: GoalStatus
    due_on: dt.date | None
    progress: Decimal
    key_results: list[KeyResult]
    can_edit: bool
    created_at: Instant
    updated_at: Instant
    version: int


class GoalCreate(BaseModel):
    """A new goal, for yourself, someone in your reporting subtree, or (HR) anyone.

    Key results are added to it afterwards, one by one.

    Attributes:
        title: What is to be achieved.
        description: More about it.
        employee_id: Whose goal it is; yours when left out.
        cycle_id: The review cycle it counts towards, if any.
        due_on: When it should be achieved.
    """

    title: Title
    description: Description | None = None
    employee_id: uuid.UUID | None = None
    cycle_id: uuid.UUID | None = None
    due_on: dt.date | None = None


class GoalUpdate(BaseModel):
    """Changes to a goal. Goals are never deleted: a goal given up is `dropped`.

    Attributes:
        title: What is to be achieved.
        description: More about it; `null` clears it.
        cycle_id: The review cycle it counts towards; `null` clears it.
        due_on: When it should be achieved; `null` clears it.
        status: `active`, `done` or `dropped`.
    """

    title: Title | None = None
    description: Description | None = None
    cycle_id: uuid.UUID | None = None
    due_on: dt.date | None = None
    status: GoalStatus | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        _refuse_nulls(self, CLEARABLE_GOAL_FIELDS)
        return self


class Review(BaseModel):
    """One person's review in a cycle.

    The manager's fields stay empty until the review is completed: nothing is saved as a draft.

    Attributes:
        id: Its id.
        cycle_id: The cycle.
        employee: Who is reviewed.
        reviewer: Who writes the manager's review; `null` when HR does.
        status: `self_pending`, `manager_pending` or `completed`.
        self_rating: The reviewee's rating of themselves, 1 to 5.
        self_text: The reviewee's assessment.
        self_submitted_at: When the reviewee submitted it.
        manager_rating: The manager's rating, 1 to 5.
        manager_text: The manager's assessment.
        manager_submitted_at: When the review was completed.
        can_submit_self: Whether you may submit the self review now.
        can_submit_manager: Whether you may submit the manager's review now.
        version: For `If-Match`.
    """

    id: uuid.UUID
    cycle_id: uuid.UUID
    employee: EmployeeCard
    reviewer: EmployeeCard | None
    status: ReviewStatus
    self_rating: int | None
    self_text: str | None
    self_submitted_at: Instant | None
    manager_rating: int | None
    manager_text: str | None
    manager_submitted_at: Instant | None
    can_submit_self: bool
    can_submit_manager: bool
    version: int


class SelfReviewSubmit(BaseModel):
    """The reviewee's own assessment.

    Attributes:
        rating: How they rate themselves, 1 to 5.
        text: Their assessment, 20 to 5,000 characters.
    """

    rating: Rating
    text: ReviewText


class ManagerReviewSubmit(BaseModel):
    """The reviewer's assessment, which completes the review.

    Attributes:
        rating: Their rating, 1 to 5.
        text: Their assessment, 20 to 5,000 characters.
    """

    rating: Rating
    text: ReviewText


class NineBoxPlacement(BaseModel):
    """Where someone sits on the 9-box of a cycle.

    Attributes:
        id: Its id.
        cycle_id: The cycle.
        employee: Who is placed.
        performance: Performance, across the grid: 1 (low) to 3 (high).
        potential: Potential, up the grid: 1 (low) to 3 (high).
        note: Why, for the calibration discussion.
        can_place: Whether you may move them: they are in your reporting subtree, or you are in
            HR.
        placed_at: When they were placed or last moved.
        version: For `If-Match`.
    """

    id: uuid.UUID
    cycle_id: uuid.UUID
    employee: EmployeeCard
    performance: int
    potential: int
    note: str | None
    can_place: bool
    placed_at: Instant
    version: int


class NineBoxCandidate(BaseModel):
    """Someone reviewed in the cycle who is not on the 9-box yet.

    Attributes:
        employee: Who.
        suggested_performance: The performance their completed review suggests (a manager's
            rating of 1-2 is 1, 3 is 2, 4-5 is 3); `null` until it is completed.
        can_place: Whether you may place them.
    """

    employee: EmployeeCard
    suggested_performance: int | None
    can_place: bool


class NineBox(BaseModel):
    """The 9-box of a cycle, as far as you may see it.

    Managers see their reporting subtree, HR and admins everyone; nobody is on their own board.

    Attributes:
        cycle_id: The cycle.
        department_id: The department it is limited to, if any.
        placements: The people placed.
        unplaced: The people reviewed in the cycle and not placed yet.
    """

    cycle_id: uuid.UUID
    department_id: uuid.UUID | None
    placements: list[NineBoxPlacement]
    unplaced: list[NineBoxCandidate]


class NineBoxPlace(BaseModel):
    """Where to place someone, or move them to.

    Attributes:
        performance: Performance, 1 (low) to 3 (high).
        potential: Potential, 1 (low) to 3 (high).
        note: Why; kept as it is when left out, cleared by `null`.
    """

    performance: Level
    potential: Level
    note: NineBoxNote | None = None
