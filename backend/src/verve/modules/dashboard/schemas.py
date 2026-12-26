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
        headcount: People in it employed today, as the summary's headcount counts.
    """

    department: DepartmentRef
    headcount: int


class LocationHeadcount(BaseModel):
    """How many people an office has.

    Attributes:
        location: The office.
        headcount: People there employed today, as the summary's headcount counts.
    """

    location: LocationRef
    headcount: int


class JoiningDay(BaseModel):
    """People hired who start on one day after today; they count in the headcount from it.

    Attributes:
        day: Their start date.
        people: How many start that day.
    """

    day: date
    people: int


class DashboardSummary(BaseModel):
    """The Command Center's headline numbers; all of them are public directory facts.

    Attributes:
        headcount: People employed today: joined, and their last day not reached (active or on
            notice), as Analytics counts.
        active: People employed today who are active (not on notice).
        joiners_last_30_days: People who joined in the last 30 days, newest first.
        joining: People hired who have not started yet, by start date, soonest first (up to ten
            dates).
        by_department: Headcount per department, largest first.
        by_location: Headcount per office, largest first.
        as_of: The day the numbers describe.
    """

    headcount: int
    active: int
    joiners_last_30_days: list[EmployeeCard]
    joining: list[JoiningDay]
    by_department: list[DepartmentHeadcount]
    by_location: list[LocationHeadcount]
    as_of: date
