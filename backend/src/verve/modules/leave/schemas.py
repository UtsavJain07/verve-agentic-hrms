"""Request and response bodies of the leave module.

Days are decimals sent as strings, such as `"1.5"`, like every other decimal of the API.
"""

import datetime as dt
import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from verve.core.schemas import Instant
from verve.core.workdays import Half
from verve.modules.leave.models import AccrualKind, AvailabilityStatus, EntryType, RequestStatus
from verve.modules.org.schemas import EmployeeCard

Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z]{2,5}$")]
TypeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
# Quotas and caps are whole or half days, at most a year's worth.
Quota = Annotated[Decimal, Field(ge=0, le=366, multiple_of=Decimal("0.5"))]
# An adjustment moves a balance by whole or half days, either way.
AdjustmentDays = Annotated[Decimal, Field(ge=-366, le=366, multiple_of=Decimal("0.5"))]


class LeaveType(BaseModel):
    """A kind of leave and its policy.

    Attributes:
        id: Its id.
        code: Short code, such as `EL`.
        name: Its name.
        annual_quota: Days credited per year.
        accrual: `monthly` (a twelfth each month) or `upfront` (the year's quota at once).
        carry_forward_cap: The most days that survive the end of a year; the rest expire.
        encashable: Whether unused days can be paid out.
        half_day_allowed: Whether half days may be taken.
        max_consecutive: The longest leave, in working days, before it is flagged.
        doc_after_days: Leave longer than this needs a document.
        paid: Whether it is paid.
        allow_negative: Whether the balance may go below zero.
        active: Whether people may apply for it.
        version: For `If-Match`.
    """

    id: uuid.UUID
    code: str
    name: str
    annual_quota: Decimal
    accrual: AccrualKind
    carry_forward_cap: Decimal
    encashable: bool
    half_day_allowed: bool
    max_consecutive: int | None
    doc_after_days: int | None
    paid: bool
    allow_negative: bool
    active: bool
    version: int


class LeaveTypeCreate(BaseModel):
    """A new leave type (HR)."""

    code: Code
    name: TypeName
    annual_quota: Quota
    accrual: AccrualKind
    carry_forward_cap: Quota = Decimal(0)
    encashable: bool = False
    half_day_allowed: bool = True
    max_consecutive: Annotated[int | None, Field(ge=1, le=366)] = None
    doc_after_days: Annotated[int | None, Field(ge=1, le=366)] = None
    paid: bool = True
    allow_negative: bool = False


class LeaveTypeUpdate(BaseModel):
    """Changes to a leave type (HR); only the fields sent change. The code never changes."""

    name: TypeName | None = None
    annual_quota: Quota | None = None
    carry_forward_cap: Quota | None = None
    encashable: bool | None = None
    half_day_allowed: bool | None = None
    max_consecutive: Annotated[int | None, Field(ge=1, le=366)] = None
    doc_after_days: Annotated[int | None, Field(ge=1, le=366)] = None
    paid: bool | None = None
    allow_negative: bool | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def _refuse_null_for_required_fields(self) -> Self:
        for field in sorted(self.model_fields_set - {"max_consecutive", "doc_after_days"}):
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null; leave it out to keep the current value")
        return self


class Balance(BaseModel):
    """Someone's balance of one leave type.

    Attributes:
        leave_type_id: The leave type.
        code: Its code.
        name: Its name.
        annual_quota: Its yearly quota, for drawing the balance against.
        paid: Whether it is paid.
        balance: The sum of the ledger.
        pending: Days asked for and not yet decided.
        available: What a new request may still use: balance minus pending.
        accrued_this_year: Accruals credited for this year.
        used_this_year: Days consumed this year, less what came back.
    """

    leave_type_id: uuid.UUID
    code: str
    name: str
    annual_quota: Decimal
    paid: bool
    balance: Decimal
    pending: Decimal
    available: Decimal
    accrued_this_year: Decimal
    used_this_year: Decimal


class Balances(BaseModel):
    """Someone's balances, one per leave type.

    Attributes:
        employee_id: Whose balances.
        year: The year the yearly figures are for.
        items: One balance per leave type, by code.
    """

    employee_id: uuid.UUID
    year: int
    items: list[Balance]


class LedgerItem(BaseModel):
    """One ledger entry.

    Attributes:
        id: Its id.
        employee_id: Whose balance it changes.
        leave_type_id: Which leave type.
        entry_type: What it records.
        days: Signed days: credits positive, debits negative.
        period: The month (`2026-11`) or year (`2026`) it belongs to.
        ref_type: The kind of record behind it, such as `leave_request`.
        ref_id: That record's id.
        note: Why, for adjustments.
        created_at: When it was written.
    """

    id: uuid.UUID
    employee_id: uuid.UUID
    leave_type_id: uuid.UUID
    entry_type: EntryType
    days: Decimal
    period: str
    ref_type: str | None
    ref_id: uuid.UUID | None
    note: str | None
    created_at: Instant


class Adjustment(BaseModel):
    """HR's correction of a balance, with the reason (audited).

    Attributes:
        employee_id: Whose balance.
        leave_type_id: Which leave type.
        days: Days to add (positive) or take away (negative).
        note: Why.
    """

    employee_id: uuid.UUID
    leave_type_id: uuid.UUID
    days: AdjustmentDays
    note: Reason

    @model_validator(mode="after")
    def _refuse_zero(self) -> Self:
        if self.days == 0:
            raise ValueError("days must not be zero")
        return self


class LeaveRange(BaseModel):
    """Which leave, and from which half-day to which half-day.

    Attributes:
        leave_type_id: The leave type.
        start_date: The first date.
        end_date: The last date.
        start_half: `second` to start after lunch on the first date.
        end_half: `first` to end at lunch on the last date.
        employee_id: Who is off: yourself when left out; a manager may name someone in their
            reporting line, HR and admins anyone.
    """

    leave_type_id: uuid.UUID
    start_date: dt.date
    end_date: dt.date
    start_half: Half = Half.FIRST
    end_half: Half = Half.SECOND
    employee_id: uuid.UUID | None = None


class LeaveApplication(LeaveRange):
    """A request for leave.

    Attributes:
        reason: Why, for the approver.
    """

    reason: Reason


class PreviewFlag(StrEnum):
    """Something about a leave request the applicant or the approver should know.

    `half_day_not_allowed`, `no_working_days`, `overlaps_own`, `insufficient_balance`,
    `type_inactive` and `out_of_range` stop the request; the others are warnings.
    """

    HALF_DAY_NOT_ALLOWED = "half_day_not_allowed"
    NO_WORKING_DAYS = "no_working_days"
    OVERLAPS_OWN = "overlaps_own"
    INSUFFICIENT_BALANCE = "insufficient_balance"
    TYPE_INACTIVE = "type_inactive"
    OUT_OF_RANGE = "out_of_range"
    OVER_MAX_CONSECUTIVE = "over_max_consecutive"
    DOCUMENT_NEEDED = "document_needed"
    NEGATIVE_BALANCE = "negative_balance"
    STARTS_IN_PAST = "starts_in_past"


BLOCKING_FLAGS = frozenset(
    {
        PreviewFlag.HALF_DAY_NOT_ALLOWED,
        PreviewFlag.NO_WORKING_DAYS,
        PreviewFlag.OVERLAPS_OWN,
        PreviewFlag.INSUFFICIENT_BALANCE,
        PreviewFlag.TYPE_INACTIVE,
        PreviewFlag.OUT_OF_RANGE,
    }
)


class OwnLeave(BaseModel):
    """One of your own requests that a new request would overlap.

    Attributes:
        id: The request.
        code: Its code.
        start_date: Its first date.
        end_date: Its last date.
        status: Pending or approved.
    """

    id: uuid.UUID
    code: str
    start_date: dt.date
    end_date: dt.date
    status: RequestStatus


class Absence(BaseModel):
    """Someone who is out, from the public availability: dates and status, nothing else.

    Attributes:
        employee: Who.
        starts_on: The first date.
        ends_on: The last date.
        half_day_start: Whether only the second half of the first date is off.
        half_day_end: Whether only the first half of the last date is off.
        status: `pending` (asked for) or `approved`.
    """

    employee: EmployeeCard
    starts_on: dt.date
    ends_on: dt.date
    half_day_start: bool
    half_day_end: bool
    status: AvailabilityStatus


class Preview(BaseModel):
    """What a leave request would cost and whom it would affect; nothing is written.

    Attributes:
        days: Working days the request takes.
        working_dates: The working dates it takes.
        half_dates: The dates of which only one half is taken.
        holidays_skipped: Holidays in the range, not counted.
        weekends_skipped: Weekend dates in the range, not counted.
        balance_before: The balance now.
        pending_days: Days of other requests of this type still waiting for a decision.
        balance_after: What would be left: balance minus pending minus this request.
        overlaps_own: Your requests that overlap this one.
        team_out: Teammates who are out on any of these dates.
        flags: What to know; see `PreviewFlag`.
        can_apply: Whether the request may be sent as it is.
    """

    days: Decimal
    working_dates: list[dt.date]
    half_dates: list[dt.date]
    holidays_skipped: list[dt.date]
    weekends_skipped: list[dt.date]
    balance_before: Decimal
    pending_days: Decimal
    balance_after: Decimal
    overlaps_own: list[OwnLeave]
    team_out: list[Absence]
    flags: list[PreviewFlag]
    can_apply: bool


class LeaveTypeRef(BaseModel):
    """A leave type named on a request.

    Attributes:
        id: Its id.
        code: Its code.
        name: Its name.
    """

    id: uuid.UUID
    code: str
    name: str


class LeaveRequest(BaseModel):
    """A leave request.

    Attributes:
        id: Its id.
        code: Its readable code, such as `LV-0042`.
        employee: Who is off.
        leave_type: Which leave.
        start_date: The first date.
        end_date: The last date (earlier than asked after a withdrawal).
        start_half: The half the leave starts with.
        end_half: The half the leave ends with.
        days: Working days taken.
        reason: Why.
        status: Where it stands.
        decided_at: When it was approved or rejected.
        approval_id: Its latest approval.
        created_at: When it was asked for.
        version: For `If-Match`.
    """

    id: uuid.UUID
    code: str
    employee: EmployeeCard
    leave_type: LeaveTypeRef
    start_date: dt.date
    end_date: dt.date
    start_half: Half
    end_half: Half
    days: Decimal
    reason: str
    status: RequestStatus
    decided_at: Instant | None
    approval_id: uuid.UUID | None
    created_at: Instant
    version: int


class TeamCalendar(BaseModel):
    """A team's leave between two dates, from the public availability.

    Attributes:
        manager_id: The manager whose team it is.
        start: The first date.
        end: The last date.
        members: The manager and their direct reports.
        absences: Their absences that touch the range.
    """

    manager_id: uuid.UUID
    start: dt.date
    end: dt.date
    members: list[EmployeeCard]
    absences: list[Absence]
