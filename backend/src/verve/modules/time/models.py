"""Tables of the time module (migration 0007)."""

import datetime as dt
import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum


class AttendanceStatus(StrEnum):
    """What a person's day was."""

    PRESENT = "present"
    WFH = "wfh"
    HALF_DAY = "half_day"
    ABSENT = "absent"
    ON_LEAVE = "on_leave"
    HOLIDAY = "holiday"
    WEEKEND = "weekend"
    NEEDS_REGULARISATION = "needs_regularisation"


class WorkMode(StrEnum):
    """Where a person worked."""

    OFFICE = "office"
    WFH = "wfh"


class AttendanceSource(StrEnum):
    """What wrote an attendance row."""

    WEB = "web"
    REGULARISATION = "regularisation"
    SYSTEM = "system"
    SEED = "seed"


class RegularisationStatus(StrEnum):
    """Where a correction of attendance stands."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class Holiday(Entity, Base):
    """A public holiday at an office.

    Attributes:
        location_id: The office.
        date: The day.
        name: What it celebrates.
        optional: Whether it is an optional holiday, which still counts as a working day.
    """

    __tablename__ = "holidays"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    location_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.locations.id"))
    date: Mapped[dt.date]
    name: Mapped[str]
    optional: Mapped[bool]


class Attendance(Entity, Base):
    """One person's day.

    Attributes:
        employee_id: Whose day it is.
        work_date: The day, in their office's time zone.
        status: What the day was.
        check_in: When they clocked in.
        check_out: When they clocked out.
        minutes: Minutes between the two.
        mode: Office or home.
        source: What wrote the row.
        note: Why, when the system wrote it.
    """

    __tablename__ = "attendance"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    work_date: Mapped[dt.date]
    status: Mapped[AttendanceStatus] = mapped_column(TextEnum(AttendanceStatus))
    check_in: Mapped[dt.datetime | None]
    check_out: Mapped[dt.datetime | None]
    minutes: Mapped[int | None]
    mode: Mapped[WorkMode | None] = mapped_column(TextEnum(WorkMode))
    source: Mapped[AttendanceSource] = mapped_column(TextEnum(AttendanceSource))
    note: Mapped[str | None]


class Regularisation(Entity, Base):
    """A request to correct a day's attendance, decided through an approval.

    Attributes:
        employee_id: Whose day.
        work_date: The day.
        requested: The corrected times and mode, as local `HH:MM` strings.
        reason: Why the record is wrong.
        status: Where the request stands.
        agent_action_ref: `<run id>:<action id>` when the assistant created it after the person
            approved its proposal; unique, so the same action never creates a second request.
    """

    __tablename__ = "regularisations"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    work_date: Mapped[dt.date]
    requested: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reason: Mapped[str]
    status: Mapped[RegularisationStatus] = mapped_column(TextEnum(RegularisationStatus))
    agent_action_ref: Mapped[str | None] = mapped_column(default=None)
