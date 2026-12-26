"""Request and response bodies of the people, org, department and location endpoints.

The web client is generated from these schemas, so their class names are part of the API.
Partial updates (`...Update`) change only the fields the request sends; sending `null` clears an
optional field and is refused for a required one.
"""

import uuid
from datetime import date
from decimal import Decimal
from enum import StrEnum
from functools import cache
from typing import Annotated, Final, Self
from zoneinfo import available_timezones

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StringConstraints,
    model_validator,
)

from verve.core.schemas import Email
from verve.core.security import Role
from verve.modules.org.models import EmployeeStatus, EmploymentType

MAX_SKILLS: Final = 30

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Grade = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
Skill = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
# Spaces around the text do not count toward the length, so blanks alone are never a reason.
BreakGlassReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=10, max_length=200)
]
Phone = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9][0-9 ()-]{5,22}[0-9]$")
]
AddressLine = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _upper_case(value: object) -> object:
    # Constraints check the pattern before `to_upper` would apply, so "eng" is fixed up first.
    return value.upper() if isinstance(value, str) else value


DepartmentCode = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=r"^[A-Z][A-Z0-9]{1,9}$"),
    BeforeValidator(_upper_case),
]
StateCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z]{2}$")]
Hue = Annotated[int, Field(ge=0, le=7, description="Index of the department colour, 0-7.")]


@cache
def _time_zone_names() -> frozenset[str]:
    return frozenset(available_timezones())


def _check_time_zone(name: str) -> str:
    # A lookup in the list of zones, not a file lookup: file names are case-insensitive on some
    # systems, so "asia/kolkata" would pass on a laptop and fail on a server.
    if name not in _time_zone_names():
        raise ValueError("must be an IANA time zone such as Asia/Kolkata")
    return name


TimeZoneName = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=64), AfterValidator(_check_time_zone)
]


class PeopleSort(StrEnum):
    """How the people list is ordered."""

    NAME = "name"
    CODE = "code"
    JOIN_DATE = "join_date"


class DepartmentRef(BaseModel):
    """A department, as shown on a person's card.

    Attributes:
        id: The department's id.
        name: Its name.
        hue: Its colour, 0-7.
    """

    id: uuid.UUID
    name: str
    hue: int


class LocationRef(BaseModel):
    """An office, as shown on a person's card.

    Attributes:
        id: The office's id.
        name: Its name.
        city: Its city.
    """

    id: uuid.UUID
    name: str
    city: str


class ManagerRef(BaseModel):
    """A person's manager, as shown on their card.

    Attributes:
        id: The manager's employee id.
        name: The manager's full name.
        code: The manager's employee code.
    """

    id: uuid.UUID
    name: str
    code: str


class EmployeeCard(BaseModel):
    """A person's public card: what every signed-in user may see.

    Attributes:
        id: The employee id.
        code: The employee code, such as `EMP-1042`.
        name: First and last name.
        preferred_name: The name they go by, if different.
        title: Job title.
        grade: Grade.
        department: Their department.
        location: Their office.
        manager: Their manager, if any.
        status: `active`, `notice` or `exited`.
        join_date: First working day.
        tile_color: Avatar tile colour, `#rrggbb`.
        skills: Skills.
        work_email: Work email.
    """

    id: uuid.UUID
    code: str
    name: str
    preferred_name: str | None
    title: str
    grade: str
    department: DepartmentRef
    location: LocationRef
    manager: ManagerRef | None
    status: EmployeeStatus
    join_date: date
    tile_color: str
    skills: list[str]
    work_email: str


class Employee(EmployeeCard):
    """A person's public record, with the version to send back in `If-Match`.

    Attributes:
        direct_reports_count: How many people (not exited) report to them directly.
        employment_type: How the person is employed.
        exit_date: Last working day, once known.
        version: The record's version; the `ETag` carries it too.
    """

    direct_reports_count: int
    employment_type: EmploymentType
    exit_date: date | None
    version: int


class EmployeeCreate(BaseModel):
    """A new hire.

    Attributes:
        first_name: First name.
        last_name: Last name.
        preferred_name: The name they go by, if different.
        work_email: Work email; also their sign-in email when a user is created.
        title: Job title.
        grade: Grade.
        department_id: Their department.
        location_id: Their office.
        manager_id: Their manager, if any.
        employment_type: How the person is employed.
        join_date: First working day.
        skills: Skills, for search.
        create_user: Whether to create a user who can sign in (without a password at first).
        role: The new user's role. Only admins may create admins.
    """

    first_name: Name
    last_name: Name
    preferred_name: Name | None = None
    work_email: Email
    title: Title
    grade: Grade
    department_id: uuid.UUID
    location_id: uuid.UUID
    manager_id: uuid.UUID | None = None
    employment_type: EmploymentType
    join_date: date
    skills: list[Skill] = Field(default_factory=list, max_length=MAX_SKILLS)
    create_user: bool = True
    role: Role = Role.EMPLOYEE


class EmployeeUpdate(BaseModel):
    """Corrections to a person's public record. Job changes go through a transfer.

    Attributes:
        first_name: First name.
        last_name: Last name.
        preferred_name: The name they go by; `null` clears it.
        title: Job title.
        grade: Grade.
        skills: Skills.
        work_email: Work email.
    """

    first_name: Name | None = None
    last_name: Name | None = None
    preferred_name: Name | None = None
    title: Title | None = None
    grade: Grade | None = None
    skills: list[Skill] | None = Field(default=None, max_length=MAX_SKILLS)
    work_email: Email | None = None

    @model_validator(mode="after")
    def _refuse_null_for_required_fields(self) -> Self:
        _refuse_nulls(self, {"preferred_name"})
        return self


class Address(BaseModel):
    """A postal address.

    Attributes:
        line1: First line.
        line2: Second line, if any.
        city: City.
        state: State.
        postal_code: PIN or postal code.
        country: Country.
    """

    line1: AddressLine
    line2: AddressLine | None
    city: Name
    state: Name
    postal_code: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=3, max_length=12)
    ]
    country: Name


class EmergencyContact(BaseModel):
    """Whom to call in an emergency.

    Attributes:
        name: Their name.
        relationship: How they are related, such as `spouse`.
        phone: Their phone number.
    """

    name: Name
    relationship: Name
    phone: Phone


class EmployeePrivate(BaseModel):
    """A person's private record: only they, their managers up the line, HR and admins see it.

    Attributes:
        employee_id: The person.
        personal_email: Personal email.
        phone: Phone number.
        dob: Date of birth.
        address: Postal address.
        emergency: Emergency contact.
        bank_masked: Bank account number, all but the last four digits masked.
        pan_masked: PAN, all but the last four characters masked.
        version: The record's version; the `ETag` carries it too.
    """

    employee_id: uuid.UUID
    personal_email: str | None
    phone: str | None
    dob: date | None
    address: Address | None
    emergency: EmergencyContact | None
    bank_masked: str | None
    pan_masked: str | None
    version: int


class PrivateSelfUpdate(BaseModel):
    """What people may change in their own private record; `null` clears a field.

    Attributes:
        phone: Phone number.
        address: Postal address.
        emergency: Emergency contact.
    """

    phone: Phone | None = None
    address: Address | None = None
    emergency: EmergencyContact | None = None


class StructureRef(BaseModel):
    """A salary structure, as shown on a pay revision.

    Attributes:
        id: The structure's id.
        name: Its name.
    """

    id: uuid.UUID
    name: str


class Compensation(BaseModel):
    """One pay revision.

    Attributes:
        id: The revision's id.
        effective_from: The first day it applies.
        annual_ctc: Annual cost to company, as a decimal string such as `"1850000.00"`.
        currency: ISO 4217 currency code.
        reason: Why the pay changed.
        structure: The salary structure that splits it; `null` means whichever structure is
            the default when payroll is computed.
    """

    id: uuid.UUID
    effective_from: date
    annual_ctc: Decimal
    currency: str
    reason: str
    structure: StructureRef | None = None


class CompensationCreate(BaseModel):
    """A new pay revision (HR); the history keeps every earlier one.

    Attributes:
        effective_from: The first day it applies: on or after the join date, and not before
            the first day of the previous month.
        annual_ctc: Annual cost to company in rupees, such as `"1850000.00"`.
        structure_id: An active salary structure; left out, the default one applies.
        reason: Why the pay changes, such as `annual revision`.
    """

    effective_from: date
    annual_ctc: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
    structure_id: uuid.UUID | None = None
    reason: Reason


class Transfer(BaseModel):
    """A job change: new department, manager, office, title or grade, from a date.

    Attributes:
        effective_from: The first day of the new job; today or earlier.
        department_id: The new department.
        manager_id: The new manager.
        location_id: The new office.
        title: The new title.
        grade: While the ladder has grades it must be one of them; a move up or down between
            ranked grades is a promotion or a demotion, any other change a transfer.
        reason: Why the job changes, kept in the audit log.
    """

    effective_from: date
    department_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    title: Title | None = None
    grade: Grade | None = None
    reason: Reason


class ExitRequest(BaseModel):
    """Someone is leaving.

    Attributes:
        exit_date: Last working day. Until then the person is on notice.
        reason: Why they leave.
    """

    exit_date: date
    reason: Reason


class OrgNode(BaseModel):
    """One person in the org chart, with the people who report to them.

    Attributes:
        employee: The person.
        children: Their direct reports, down to the requested depth.
        has_more: Whether they have direct reports that were left out (below the depth).
    """

    employee: EmployeeCard
    children: list["OrgNode"]
    has_more: bool


class Department(BaseModel):
    """A department.

    Attributes:
        id: The department's id.
        name: Its name.
        code: Its short code, such as `ENG`.
        parent_id: The department it belongs to, if any.
        head: The person who leads it.
        hue: Its colour, 0-7.
        headcount: How many people it employs today, as the Command Center counts them.
        joining: How many people hired into it have not started yet.
        version: Its version, to send back in `If-Match`.
    """

    id: uuid.UUID
    name: str
    code: str
    parent_id: uuid.UUID | None
    head: EmployeeCard | None
    hue: int
    headcount: int
    joining: int
    version: int


class DepartmentCreate(BaseModel):
    """A new department.

    Attributes:
        name: Its name.
        code: A unique short code: a capital letter, then 1-9 capitals or digits.
        parent_id: The department it belongs to, if any.
        head_employee_id: The person who leads it, if known.
        hue: Its colour, 0-7.
    """

    name: Name
    code: DepartmentCode
    parent_id: uuid.UUID | None = None
    head_employee_id: uuid.UUID | None = None
    hue: Hue


class DepartmentUpdate(BaseModel):
    """Changes to a department; `null` clears the parent or the head.

    Attributes:
        name: Its name.
        parent_id: The department it belongs to.
        head_employee_id: The person who leads it.
        hue: Its colour, 0-7.
    """

    name: Name | None = None
    parent_id: uuid.UUID | None = None
    head_employee_id: uuid.UUID | None = None
    hue: Hue | None = None

    @model_validator(mode="after")
    def _refuse_null_for_required_fields(self) -> Self:
        _refuse_nulls(self, {"parent_id", "head_employee_id"})
        return self


class Location(BaseModel):
    """An office.

    Attributes:
        id: The office's id.
        name: Its name.
        city: Its city.
        state_code: Its two-letter state code.
        timezone: Its IANA time zone.
        headcount: How many people work there today, as the Command Center counts them.
    """

    id: uuid.UUID
    name: str
    city: str
    state_code: str
    timezone: str
    headcount: int


class LocationCreate(BaseModel):
    """A new office.

    Attributes:
        name: Its name.
        city: Its city.
        state_code: Its two-letter state code, such as `KA`.
        timezone: Its IANA time zone, such as `Asia/Kolkata`.
    """

    name: Name
    city: Name
    state_code: StateCode
    timezone: TimeZoneName


def _refuse_nulls(update: BaseModel, nullable: set[str]) -> None:
    """Raise if a partial update sends `null` for a field that cannot be empty."""
    for field in sorted(update.model_fields_set - nullable):
        if getattr(update, field) is None:
            raise ValueError(f"{field} cannot be null; leave it out to keep the current value")
