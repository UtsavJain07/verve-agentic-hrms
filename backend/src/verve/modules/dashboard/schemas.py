"""Response bodies of the dashboard endpoints.

The web client is generated from these schemas, so their class names are part of the API.
"""

from datetime import date

from pydantic import BaseModel

from verve.modules.org.schemas import DepartmentRef, EmployeeCard, LocationRef


class DepartmentHeadcount(BaseModel):
    """How many people a department has.

    Attributes:
        department: The department.
        headcount: People in it who have not left.
    """

    department: DepartmentRef
    headcount: int


class LocationHeadcount(BaseModel):
    """How many people an office has.

    Attributes:
        location: The office.
        headcount: People there who have not left.
    """

    location: LocationRef
    headcount: int


class DashboardSummary(BaseModel):
    """The Command Center's headline numbers; all of them are public directory facts.

    Attributes:
        headcount: People who have not left (active or on notice).
        active: People who are active (not on notice).
        joiners_last_30_days: People who joined in the last 30 days, newest first.
        by_department: Headcount per department, largest first.
        by_location: Headcount per office, largest first.
        as_of: The day the numbers describe.
    """

    headcount: int
    active: int
    joiners_last_30_days: list[EmployeeCard]
    by_department: list[DepartmentHeadcount]
    by_location: list[LocationHeadcount]
    as_of: date
