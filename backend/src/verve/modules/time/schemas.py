"""Request and response bodies of the time module."""

import datetime as dt
import uuid
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from verve.core.schemas import Instant
from verve.modules.org.schemas import EmployeeCard
from verve.modules.time.models import (
    AttendanceSource,
    AttendanceStatus,
    RegularisationStatus,
    WorkMode,
)

LocalTime = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
"""A local time of day, `HH:MM` in 24-hour form."""


class ClockAction(StrEnum):
    """Clock in or clock out."""

    IN = "in"
    OUT = "out"


class ClockRequest(BaseModel):
    """A punch.

    Attributes:
        action: In or out.
        mode: Where you work today; only read when clocking in.
    """

    action: ClockAction
    mode: WorkMode = WorkMode.OFFICE


class AttendanceDay(BaseModel):
    """One day of someone's attendance; days without a row are derived.

    Attributes:
        date: The day.
        status: What the day was; `null` for days still to come, today before clocking in, and
            days before joining or after leaving.
        check_in: When they clocked in.
        check_out: When they clocked out.
        minutes: Minutes worked.
        mode: Office or home.
        source: What recorded it; `null` for derived days.
        note: Why the system recorded it, if it did.
        holiday: The holiday's name, on holidays (optional ones included).
        version: The row's version, `null` for derived days.
    """

    date: dt.date
    status: AttendanceStatus | None
    check_in: Instant | None = None
    check_out: Instant | None = None
    minutes: int | None = None
    mode: WorkMode | None = None
    source: AttendanceSource | None = None
    note: str | None = None
    holiday: str | None = None
    version: int | None = None


class AttendanceMonth(BaseModel):
    """Someone's attendance over a range of days, with a count per status.

    Attributes:
        employee_id: Whose attendance.
        start: The first day.
        end: The last day.
        days: Every day of the range, in order.
        totals: How many days had each status.
    """

    employee_id: uuid.UUID
    start: dt.date
    end: dt.date
    days: list[AttendanceDay]
    totals: dict[AttendanceStatus, int]


class TeamMemberDay(BaseModel):
    """One team member on the team board.

    Attributes:
        employee: Who.
        day: Their attendance that day.
        on_leave: Whether approved leave covers the day (from the public availability).
    """

    employee: EmployeeCard
    day: AttendanceDay
    on_leave: bool


class TeamBoard(BaseModel):
    """A manager's team on one day.

    Attributes:
        date: The day.
        manager_id: Whose direct reports.
        members: Each report and their day.
        totals: How many members had each status (`null` statuses are not counted).
    """

    date: dt.date
    manager_id: uuid.UUID
    members: list[TeamMemberDay]
    totals: dict[AttendanceStatus, int]


class RegularisationCreate(BaseModel):
    """A correction of a day's attendance.

    Attributes:
        work_date: The day to correct (today or earlier).
        check_in: The real clock-in time, local.
        check_out: The real clock-out time, local.
        mode: Where you worked.
        reason: Why the record is wrong.
    """

    work_date: dt.date
    check_in: LocalTime
    check_out: LocalTime
    mode: WorkMode = WorkMode.OFFICE
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def _check_out_after_check_in(self) -> Self:
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be later than check_in")
        return self


class Regularisation(BaseModel):
    """A correction request.

    Attributes:
        id: Its id.
        employee_id: Whose day.
        work_date: The day.
        check_in: The requested clock-in time, local.
        check_out: The requested clock-out time, local.
        mode: The requested mode.
        reason: Why.
        status: Where it stands.
        approval_id: The approval deciding it, while one is open or after it closed.
        created_at: When it was asked for.
        version: For `If-Match`.
    """

    id: uuid.UUID
    employee_id: uuid.UUID
    work_date: dt.date
    check_in: str
    check_out: str
    mode: WorkMode
    reason: str
    status: RegularisationStatus
    approval_id: uuid.UUID | None
    created_at: Instant
    version: int


class Holiday(BaseModel):
    """A public holiday at an office.

    Attributes:
        id: Its id.
        location_id: The office.
        date: The day.
        name: What it celebrates.
        optional: Whether it is optional (still a working day for leave).
    """

    id: uuid.UUID
    location_id: uuid.UUID
    date: dt.date
    name: str
    optional: bool
