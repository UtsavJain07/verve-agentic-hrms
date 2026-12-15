"""Tables of the leave module (migration 0007)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final

from sqlalchemy import Computed, ForeignKey, Numeric, text
from sqlalchemy.dialects.postgresql import INT4RANGE, Range
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum
from verve.core.workdays import Half

# The same expression as the migration's generated column; the database computes it.
SLOTS_EXPRESSION: Final = (
    "int4range((start_date - DATE '2000-01-01') * 2 "
    "+ CASE start_half WHEN 'second' THEN 1 ELSE 0 END, "
    "(end_date - DATE '2000-01-01') * 2 + CASE end_half WHEN 'second' THEN 1 ELSE 0 END + 1)"
)
DAYS: Final = Numeric(5, 2)


class AccrualKind(StrEnum):
    """How a leave type's yearly quota is credited."""

    MONTHLY = "monthly"
    UPFRONT = "upfront"


class EntryType(StrEnum):
    """What a ledger entry records. Credits are positive, debits negative."""

    ACCRUAL = "accrual"
    CONSUME = "consume"
    REVERSE = "reverse"
    ADJUST = "adjust"
    CARRY_FORWARD = "carry_forward"
    EXPIRE = "expire"


class RequestStatus(StrEnum):
    """Where a leave request stands. A partial withdrawal keeps it `approved`."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class AvailabilityStatus(StrEnum):
    """Whether someone's absence is still asked for or agreed."""

    PENDING = "pending"
    APPROVED = "approved"


class LeaveType(Entity, Base):
    """A kind of leave and its policy.

    Attributes:
        code: Short unique code, such as `EL`.
        name: Its name.
        annual_quota: Days credited per year.
        accrual: Monthly (a twelfth on the 1st of each month) or upfront (all on 1 January).
        carry_forward_cap: The most days that survive the end of a year.
        encashable: Whether unused days can be paid out.
        half_day_allowed: Whether half days may be taken.
        max_consecutive: The longest single leave, in working days, before it is flagged.
        doc_after_days: Leave longer than this many days needs a document.
        paid: Whether the leave is paid.
        allow_negative: Whether the balance may go below zero.
        active: Whether people may still apply for it.
    """

    __tablename__ = "leave_types"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    code: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    annual_quota: Mapped[Decimal] = mapped_column(DAYS)
    accrual: Mapped[AccrualKind] = mapped_column(TextEnum(AccrualKind))
    carry_forward_cap: Mapped[Decimal] = mapped_column(DAYS)
    encashable: Mapped[bool]
    half_day_allowed: Mapped[bool]
    max_consecutive: Mapped[int | None]
    doc_after_days: Mapped[int | None]
    paid: Mapped[bool]
    allow_negative: Mapped[bool]
    active: Mapped[bool]


class LedgerEntry(Base):
    """One insert-only entry of the leave ledger; a balance is the sum of its entries.

    Attributes:
        id: UUIDv7.
        employee_id: Whose balance.
        leave_type_id: Which leave type.
        entry_type: What the entry records.
        days: Signed days: credits positive, debits negative.
        period: The month (`2026-11`) or year (`2026`) it belongs to.
        ref_type: The kind of record behind it, such as `leave_request`.
        ref_id: That record's id.
        note: Why, for adjustments.
        created_at: When it was written.
    """

    __tablename__ = "leave_ledger"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    leave_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.leave_types.id"))
    entry_type: Mapped[EntryType] = mapped_column(TextEnum(EntryType))
    days: Mapped[Decimal] = mapped_column(DAYS)
    period: Mapped[str]
    ref_type: Mapped[str | None]
    ref_id: Mapped[uuid.UUID | None]
    note: Mapped[str | None]
    created_at: Mapped[datetime]


class LeaveLock(Base):
    """The row every change of a person's balance locks first, so balance checks never race.

    Attributes:
        employee_id: Whose balance it guards.
    """

    __tablename__ = "leave_locks"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"), primary_key=True)


class LeaveRequest(Entity, Base):
    """A request for leave, from a half-day to a half-day.

    Attributes:
        code: Readable unique code, such as `LV-0042`.
        employee_id: Who is off.
        leave_type_id: Which leave type.
        start_date: The first date.
        end_date: The last date.
        start_half: The half of the first date the leave starts with.
        end_half: The half of the last date the leave ends with.
        slots: The half-day slots taken, computed by the database from the dates and halves.
        days: Working days taken.
        reason: Why, for the approver.
        status: Where it stands.
        decided_at: When it was approved or rejected.
        agent_action_ref: `<run id>:<action id>` when the assistant created it after the person
            approved its proposal; unique, so the same action never creates a second request.
    """

    __tablename__ = "leave_requests"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    code: Mapped[str] = mapped_column(unique=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    leave_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.leave_types.id"))
    start_date: Mapped[date]
    end_date: Mapped[date]
    start_half: Mapped[Half] = mapped_column(TextEnum(Half))
    end_half: Mapped[Half] = mapped_column(TextEnum(Half))
    slots: Mapped[Range[int]] = mapped_column(INT4RANGE, Computed(SLOTS_EXPRESSION))
    days: Mapped[Decimal] = mapped_column(DAYS)
    reason: Mapped[str]
    status: Mapped[RequestStatus] = mapped_column(TextEnum(RequestStatus))
    decided_at: Mapped[datetime | None]
    agent_action_ref: Mapped[str | None] = mapped_column(default=None)


class Availability(Base):
    """The public projection of one leave request: who is out, when, and whether it is agreed.

    It never holds the leave type, the reason or a balance.

    Attributes:
        request_id: The request it mirrors.
        employee_id: Who is out.
        starts_on: The first date.
        ends_on: The last date.
        half_day_start: Whether only the second half of the first date is taken.
        half_day_end: Whether only the first half of the last date is taken.
        status: Pending or approved.
    """

    __tablename__ = "availability"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.leave_requests.id"), primary_key=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    starts_on: Mapped[date]
    ends_on: Mapped[date]
    half_day_start: Mapped[bool]
    half_day_end: Mapped[bool]
    status: Mapped[AvailabilityStatus] = mapped_column(TextEnum(AvailabilityStatus))
